"""1단계 검사 핸들러 — 전수 탐지 → 라우팅 → 결과·임베딩 저장 (policies.md > 3.2).

`WorkerLoop`의 `JobHandler`다. 모든 트레이스가 1단계를 거친다(미검사 0건).

- 추론(탐지·임베딩)은 스레드에서 돌려 이벤트 루프를 막지 않는다
- 라우팅은 `RoutingStep`으로 끼운다. 정책은 입력과 같은 세션에서 배치마다 읽는다.
  없으면 모두 `none`(2단계 미연결 상태)
- 1단계 비용은 0으로 기록한다(자체 CPU 추론)
- `to_stage2=True` 건은 `Stage2Step`으로 채점해 같은 트랜잭션에서 1단계 행 뒤에 저장한다.
  지출 한도는 배치마다 입력과 같은 세션에서 확인한다
- 응답이 없는 트레이스는 입력 검증 실패로 재시도 없이 `FAILED` 처리한다
"""

import asyncio
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.interfaces.protocols import Detector, Embedder
from src.interfaces.types import DetectionResult, EvalInput, RetrievedDoc, RoutingDecision
from src.shared.db import utc_now
from src.shared.models.enums import EvalLabel
from src.worker.embedding import embed_answers
from src.worker.loop import ProcessedBatch
from src.worker.metrics import WorkerMetrics
from src.worker.queue import ClaimedJob, JobError
from src.worker.results import (
    EmbeddingRow,
    EvaluationRow,
    TraceInput,
    insert_embeddings,
    insert_evaluations,
    load_traces,
)
from src.worker.routing import RoutingPolicy, RoutingStep
from src.worker.stage2 import Stage2Step

SCORE_STEP = Decimal("0.0001")  # evaluations.score NUMERIC(5,4)


def no_routing(results: Sequence[DetectionResult]) -> list[RoutingDecision]:
    return [{"trace_id": r["trace_id"], "to_stage2": False, "reason": "none"} for r in results]


def to_eval_input(trace: TraceInput) -> EvalInput:
    contexts: list[RetrievedDoc] = [
        {
            "doc_id": str(c.get("doc_id", "")),
            "text": str(c.get("text", "")),
            "score": c.get("score", 0.0),
        }
        for c in trace.contexts
        if isinstance(c, dict)
    ]
    return {
        "trace_id": trace.trace_id,
        "question": trace.question,
        "answer": trace.answer or "",
        "contexts": contexts,
    }


def stage1_row(
    trace_pk: int, evaluator_key: str, result: DetectionResult, reason: str
) -> EvaluationRow:
    return EvaluationRow(
        trace_pk=trace_pk,
        stage=1,
        evaluator_key=evaluator_key,
        score=Decimal(str(result["score"])).quantize(SCORE_STEP, rounding=ROUND_HALF_UP),
        label=EvalLabel.HALLUCINATED if result["spans"] else EvalLabel.SUPPORTED,
        hallucination_spans=[dict(s) for s in result["spans"]],
        routed_reason=reason,
        cost_usd=Decimal("0"),
        latency_ms=result["latency_ms"],
    )


class Stage1Handler:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        detector: Detector,
        embedder: Embedder | None = None,
        routing: RoutingStep | None = None,
        metrics: WorkerMetrics | None = None,
        stage2: Stage2Step | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._detector = detector
        self._embedder = embedder
        self._routing = routing
        self._stage2 = stage2
        self._metrics = metrics or WorkerMetrics.create()

    async def process(self, jobs: Sequence[ClaimedJob]) -> ProcessedBatch:
        policy: RoutingPolicy | None = None
        stage2_open = False
        async with self._sessionmaker() as session:
            traces = await load_traces(session, [j.trace_pk for j in jobs])
            if self._routing is not None:
                policy = await self._routing.current_policy(session)
            if self._stage2 is not None:
                stage2_open = await self._stage2.within_budget(session)

        errors: dict[int, JobError] = {}
        ready: list[TraceInput] = []
        for job in jobs:
            trace = traces.get(job.trace_pk)
            if trace is None or not trace.answer:
                errors[job.id] = JobError("trace has no answer to evaluate", retryable=False)
            else:
                ready.append(trace)
        if not ready:
            return ProcessedBatch(errors=errors)

        results = await asyncio.to_thread(
            self._detector.detect_batch, [to_eval_input(t) for t in ready]
        )
        self._metrics.stage1_batch_size.record(len(ready), {"detector": self._detector.name})
        for r in results:
            self._metrics.job_duration.record(r["latency_ms"], {"stage": "1"})
        decisions = (
            self._routing.decide(results, policy)
            if self._routing is not None and policy is not None
            else no_routing(results)
        )
        rows = [
            stage1_row(t.trace_pk, self._detector.name, r, d["reason"])
            for t, r, d in zip(ready, results, decisions, strict=True)
        ]
        judged: list[EvaluationRow] = []
        if self._stage2 is not None and stage2_open:
            judged = await self._stage2.run(
                [
                    (t.trace_pk, to_eval_input(t), d["reason"])
                    for t, d in zip(ready, decisions, strict=True)
                    if d["to_stage2"]
                ]
            )
        embeddings: list[EmbeddingRow] = []
        if self._embedder is not None:
            embeddings = await asyncio.to_thread(
                embed_answers, self._embedder, [(t.trace_pk, t.answer or "") for t in ready]
            )

        async def save(session: AsyncSession) -> None:
            now = utc_now()
            await insert_evaluations(session, rows, now)
            await insert_evaluations(session, judged, now)
            await insert_embeddings(session, embeddings, now)

        return ProcessedBatch(errors=errors, save=save)
