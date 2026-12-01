"""2단계 채점 단계 — 실패 격리·마감·행 변환 (DB 불필요)."""

from collections.abc import Sequence
from decimal import Decimal

import pytest

from src.interfaces.exceptions import JudgeParseError, LLMTransientError
from src.interfaces.types import EvalInput, JudgeResult
from src.worker.stage2 import Stage2Step, stage2_row


def _item(trace_id: str) -> EvalInput:
    return {"trace_id": trace_id, "question": "Q", "answer": "A", "contexts": []}


def _result(trace_id: str, score: float = 0.66666) -> JudgeResult:
    return {
        "trace_id": trace_id,
        "score": score,
        "label": "HALLUCINATED",
        "reason": "one claim unsupported",
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "cost_usd": 0.0012345678,
        "latency_ms": 900,
    }


class FakeJudge:
    name = "judge-m-judge-v1"

    def __init__(self, failures: dict[str, Exception] | None = None) -> None:
        self.failures = failures or {}
        self.seen: list[str] = []

    def judge_batch(
        self, inputs: Sequence[EvalInput], use_batch_api: bool = False
    ) -> list[JudgeResult]:
        [item] = inputs  # 건별 호출로 실패를 격리한다
        self.seen.append(item["trace_id"])
        if item["trace_id"] in self.failures:
            raise self.failures[item["trace_id"]]
        return [_result(item["trace_id"])]


def _step(
    judge: FakeJudge, deadline: float = 100.0, clock: list[float] | None = None
) -> Stage2Step:
    ticks = iter(clock) if clock is not None else None
    return Stage2Step(
        judge,
        judge_prompt_version_id=7,
        budget_usd=Decimal("200"),
        deadline_seconds=deadline,
        monotonic=(lambda: next(ticks)) if ticks is not None else (lambda: 0.0),
    )


def test_stage2_row_rounds_and_keeps_routing_reason() -> None:
    row = stage2_row(3, "judge-m-judge-v1", _result("t"), "sample", 7)

    assert (row.stage, row.routed_reason, row.judge_prompt_version_id) == (2, "sample", 7)
    assert (row.score, row.cost_usd) == (Decimal("0.6667"), Decimal("0.001235"))
    assert (row.input_tokens, row.output_tokens, row.reason_text) == (
        10,
        5,
        "one claim unsupported",
    )


@pytest.mark.asyncio
async def test_failed_items_are_skipped_others_saved() -> None:
    judge = FakeJudge({"b": LLMTransientError("503"), "c": JudgeParseError("bad")})

    rows = await _step(judge).run(
        [(1, _item("a"), "threshold"), (2, _item("b"), "sample"), (3, _item("c"), "threshold")]
    )

    assert judge.seen == ["a", "b", "c"]
    assert [r.trace_pk for r in rows] == [1]


@pytest.mark.asyncio
async def test_stops_starting_new_items_after_deadline() -> None:
    judge = FakeJudge()

    # 시작 0s, 1번째 확인 0s, 2번째 확인 50s, 3번째 확인 130s(마감 100s 초과)
    rows = await _step(judge, clock=[0, 0, 50, 130]).run(
        [(1, _item("a"), "threshold"), (2, _item("b"), "threshold"), (3, _item("c"), "sample")]
    )

    assert judge.seen == ["a", "b"]
    assert len(rows) == 2
