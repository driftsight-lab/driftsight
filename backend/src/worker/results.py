"""검사 결과 INSERT repository — `evaluations`·`embeddings` (erd.md > 5.3, 둘 다 [IMMUTABLE]).

트랜잭션 경계는 `JobQueue.settle`이 정한다. 재처리(재시도·stale 회수) 때 이미 저장된 행이
있으면 건너뛴다. 같은 트레이스의 1단계 결과가 없는 2단계 행은 넣지 않는다(erd.md > 7. 정합성
규칙 3번, test-plan.md > 8.2-5).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import Embedding, Evaluation, Incident, Trace


@dataclass(frozen=True)
class TraceInput:
    """검사 입력으로 읽는 트레이스 필드."""

    trace_pk: int
    trace_id: str
    question: str
    answer: str | None
    contexts: list[Any]


@dataclass(frozen=True)
class EvaluationRow:
    trace_pk: int
    stage: int
    evaluator_key: str
    score: Decimal  # NUMERIC(5,4)
    routed_reason: str
    cost_usd: Decimal
    latency_ms: int
    label: str | None = None
    hallucination_spans: list[Any] | None = None
    reason_text: str | None = None
    judge_prompt_version_id: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


async def load_traces(session: AsyncSession, trace_pks: Sequence[int]) -> dict[int, TraceInput]:
    stmt = select(Trace.id, Trace.trace_id, Trace.question, Trace.answer, Trace.contexts).where(
        Trace.id.in_(trace_pks)
    )
    return {
        r.id: TraceInput(r.id, r.trace_id, r.question, r.answer, list(r.contexts or []))
        for r in (await session.execute(stmt)).all()
    }


class Stage2WithoutStage1Error(ValueError):
    """1단계 결과 없이 2단계 행을 넣으려 함 — 애플리케이션 계층에서 거부한다(8.2-5)."""


async def require_stage1(session: AsyncSession, trace_pks: Sequence[int]) -> None:
    wanted = set(trace_pks)
    stmt = select(Evaluation.trace_pk).where(Evaluation.stage == 1, Evaluation.trace_pk.in_(wanted))
    missing = wanted - set((await session.execute(stmt)).scalars())
    if missing:
        raise Stage2WithoutStage1Error(f"no stage 1 result for traces {sorted(missing)}")


async def insert_evaluations(
    session: AsyncSession, rows: Sequence[EvaluationRow], now: datetime
) -> None:
    """같은 (트레이스, 단계, 평가자) 행이 이미 있으면 건너뛴다 — 재처리 멱등.

    2단계 행은 같은 트랜잭션에서 1단계 행을 먼저 넣은 뒤에만 넣을 수 있다.
    """
    if not rows:
        return
    stage2 = [r.trace_pk for r in rows if r.stage == 2]
    if stage2:
        if any(r.stage == 1 for r in rows):
            raise ValueError("insert stage 1 and stage 2 rows in separate calls")
        await require_stage1(session, stage2)
    stmt = (
        insert(Evaluation)
        .values(
            [
                {
                    "trace_pk": r.trace_pk,
                    "stage": r.stage,
                    "evaluator_key": r.evaluator_key,
                    "score": r.score,
                    "label": r.label,
                    "hallucination_spans": r.hallucination_spans,
                    "routed_reason": r.routed_reason,
                    "reason_text": r.reason_text,
                    "judge_prompt_version_id": r.judge_prompt_version_id,
                    "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens,
                    "cost_usd": r.cost_usd,
                    "latency_ms": r.latency_ms,
                    "created_at": now,
                }
                for r in rows
            ]
        )
        .on_conflict_do_nothing(constraint="uq_evaluations_trace_stage_evaluator")
    )
    await session.execute(stmt)


@dataclass(frozen=True)
class EmbeddingRow:
    trace_pk: int
    vector: list[float]
    model_name: str


async def insert_embeddings(
    session: AsyncSession, rows: Sequence[EmbeddingRow], now: datetime
) -> None:
    if not rows:
        return
    stmt = (
        insert(Embedding)
        .values(
            [
                {
                    "trace_pk": r.trace_pk,
                    "vector": r.vector,
                    "model_name": r.model_name,
                    "created_at": now,
                }
                for r in rows
            ]
        )
        .on_conflict_do_nothing(index_elements=["trace_pk"])
    )
    await session.execute(stmt)


async def total_llm_spend_usd(session: AsyncSession) -> Decimal:
    """지금까지 기록된 LLM 지출(생성 + 2단계 채점 + 원인 분석 에이전트) — 지출 한도 판정용.

    에이전트 비용은 `incidents.agent_result.usage.cost_usd`에 있다(policies.md > 3.8).
    """
    generation = select(func.coalesce(func.sum(Trace.cost_usd), 0)).scalar_subquery()
    judging = select(func.coalesce(func.sum(Evaluation.cost_usd), 0)).scalar_subquery()
    agent_cost = Incident.agent_result["usage"]["cost_usd"].astext.cast(Numeric)
    agent = select(func.coalesce(func.sum(agent_cost), 0)).scalar_subquery()
    total = (await session.execute(select(generation + judging + agent))).scalar_one()
    return Decimal(total)
