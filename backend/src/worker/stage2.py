"""2단계 채점 단계 — policies.md > 3.2 · 6.2, interfaces.md > 5.2.

`Stage1Handler`가 라우팅 판정 뒤 `to_stage2=True` 건을 넘긴다.

- 채점 실패(호출 재시도 소진·영구 오류·파싱 실패)는 그 건의 2단계만 건너뛴다. 같은 배치의
  1단계 결과 저장과 작업 완료는 막지 않는다(감시가 감시 대상을 멈추지 않는다, 정책 6.2)
- 지출 한도(`LLM_BUDGET_USD`)에 도달하면 2단계만 멈추고 1단계는 계속한다
- 작업 점유 만료 전에 끝내도록, 배치 시작 후 `deadline_seconds`가 지나면 새 채점을 시작하지 않는다
"""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from src.interfaces.exceptions import (
    BudgetExceededError,
    JudgeParseError,
    LLMPermanentError,
    LLMRateLimitError,
    LLMTransientError,
)
from src.interfaces.protocols import Judge
from src.interfaces.types import EvalInput, JudgeResult
from src.worker.metrics import WorkerMetrics
from src.worker.results import EvaluationRow, total_llm_spend_usd

logger = logging.getLogger(__name__)

SCORE_STEP = Decimal("0.0001")  # evaluations.score NUMERIC(5,4)
COST_STEP = Decimal("0.000001")  # evaluations.cost_usd NUMERIC(12,6)
_FAILURE_REASON: dict[type[Exception], str] = {
    JudgeParseError: "parse",
    LLMRateLimitError: "llm",
    LLMTransientError: "llm",
    LLMPermanentError: "llm",
    BudgetExceededError: "llm",
}


def stage2_row(
    trace_pk: int,
    evaluator_key: str,
    result: JudgeResult,
    reason: str,
    judge_prompt_version_id: int | None,
) -> EvaluationRow:
    return EvaluationRow(
        trace_pk=trace_pk,
        stage=2,
        evaluator_key=evaluator_key,
        score=Decimal(str(result["score"])).quantize(SCORE_STEP, rounding=ROUND_HALF_UP),
        label=result["label"],
        routed_reason=reason,
        reason_text=result["reason"],
        judge_prompt_version_id=judge_prompt_version_id,
        input_tokens=result["usage"]["input_tokens"],
        output_tokens=result["usage"]["output_tokens"],
        cost_usd=Decimal(str(result["cost_usd"])).quantize(COST_STEP, rounding=ROUND_HALF_UP),
        latency_ms=result["latency_ms"],
    )


class Stage2Step:
    def __init__(
        self,
        judge: Judge,
        *,
        judge_prompt_version_id: int | None,
        budget_usd: Decimal,
        deadline_seconds: float,
        metrics: WorkerMetrics | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._judge = judge
        self._prompt_version_id = judge_prompt_version_id
        self._budget = budget_usd
        self._deadline = deadline_seconds
        self._metrics = metrics or WorkerMetrics.create()
        self._monotonic = monotonic

    async def within_budget(self, session: AsyncSession) -> bool:
        spent = await total_llm_spend_usd(session)
        if spent >= self._budget:
            logger.warning(
                "LLM budget reached (%s >= %s USD) — stage 2 paused, stage 1 continues",
                spent,
                self._budget,
            )
            return False
        return True

    async def run(self, items: Sequence[tuple[int, EvalInput, str]]) -> list[EvaluationRow]:
        """(trace_pk, 입력, 라우팅 사유) 목록을 채점한다. 실패한 건은 결과에서 빠진다."""
        started = self._monotonic()
        rows: list[EvaluationRow] = []
        for done, (trace_pk, item, reason) in enumerate(items):
            if self._monotonic() - started > self._deadline:
                logger.warning("stage 2 deadline reached — %d items skipped", len(items) - done)
                break
            try:
                [result] = await asyncio.to_thread(self._judge.judge_batch, [item])
            except tuple(_FAILURE_REASON) as exc:
                kind = _FAILURE_REASON[type(exc)]
                logger.warning("stage 2 skipped for trace %s: %s", item["trace_id"], exc)
                self._metrics.job_failed.add(1, {"reason": kind})
                continue
            self._metrics.job_duration.record(result["latency_ms"], {"stage": "2"})
            rows.append(
                stage2_row(trace_pk, self._judge.name, result, reason, self._prompt_version_id)
            )
        return rows
