"""검사 결과 INSERT repository — `evaluations`·`embeddings` (erd.md > 5.3, 둘 다 [IMMUTABLE]).

트랜잭션 경계는 `JobQueue.settle`이 정한다. 재처리(재시도·stale 회수) 때 이미 저장된 행이
있으면 건너뛴다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import Embedding, Evaluation, Trace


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


async def insert_evaluations(
    session: AsyncSession, rows: Sequence[EvaluationRow], now: datetime
) -> None:
    """같은 (트레이스, 단계, 평가자) 행이 이미 있으면 건너뛴다 — 재처리 멱등."""
    if not rows:
        return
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
