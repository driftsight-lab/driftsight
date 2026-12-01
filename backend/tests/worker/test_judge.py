"""2단계 채점기 — interfaces.md > 5.2 Judge, judge-v1.md 판정 규칙 (API 호출 없음)."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from src.interfaces.exceptions import (
    JudgeParseError,
    LLMPermanentError,
    LLMTransientError,
    PricingNotFoundError,
)
from src.interfaces.protocols import Judge
from src.interfaces.types import EvalInput, LLMMessage, LLMResponse
from src.sdk.cost import TableCostCalculator
from src.worker.judge import ClaudeJudge, JudgePrompt, parse_verdict

REPO = Path(__file__).resolve().parents[3]
PROMPT = JudgePrompt.parse(
    "judge-v1", (REPO / "configs/prompts/judge-v1.md").read_text(encoding="utf-8")
)
COST = TableCostCalculator(
    "test-pricing",
    {
        "batch_discount": 0.5,
        "models": {"judge-m": {"input": 2.0, "output": 10.0, "cache_read": 0.1}},
    },
)
ITEM: EvalInput = {
    "trace_id": "a" * 32,
    "question": "What is the capital of France?",
    "answer": "Paris is the capital. It has 3 million people.",
    "contexts": [{"doc_id": "d1", "text": "Paris is the capital of France.", "score": 0.9}],
}


def _verdict(*verdicts: str, reason: str = "r") -> str:
    claims = [{"text": f"c{i}", "verdict": v, "evidence": "[1]"} for i, v in enumerate(verdicts)]
    return json.dumps({"claims": claims, "reason": reason})


class ScriptedClient:
    def __init__(self, *outcomes: str | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[Sequence[LLMMessage]] = []

    def complete(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        max_tokens: int,
        temperature: float = 0.0,
        timeout_sec: int | None = None,
    ) -> LLMResponse:
        self.calls.append(messages)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return {
            "text": outcome,
            "model": model,
            "usage": {"input_tokens": 1000, "output_tokens": 100},
            "latency_ms": 50,
        }

    def complete_with_tools(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError


def _judge(client: ScriptedClient) -> ClaudeJudge:
    return ClaudeJudge(
        client,
        COST,
        model="judge-m",
        prompt=PROMPT,
        max_tokens=1024,
        timeout_sec=60,
        sleep=lambda _: None,
    )


def test_prompt_sections_without_header_comment() -> None:
    assert PROMPT.system.startswith("You are a strict fact-checker")
    assert "<!--" not in PROMPT.system + PROMPT.user
    messages = PROMPT.render(ITEM)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "[1] Paris is the capital of France." in messages[1]["content"]
    assert ITEM["answer"] in messages[1]["content"]
    assert "{" + "question}" not in messages[1]["content"]


def test_prompt_without_sections_is_rejected() -> None:
    with pytest.raises(ValueError):
        JudgePrompt.parse("bad", "## system\nonly system")


@pytest.mark.parametrize(
    ("verdicts", "score", "label"),
    [
        (("supported", "supported"), 1.0, "SUPPORTED"),
        (("supported", "unsupported"), 0.5, "HALLUCINATED"),
        (("supported", "supported", "contradicted"), 2 / 3, "HALLUCINATED"),
        ((), 1.0, "SUPPORTED"),
    ],
)
def test_label_and_score_are_computed_by_rule(
    verdicts: tuple[str, ...], score: float, label: str
) -> None:
    v = parse_verdict("Sure:\n" + _verdict(*verdicts, reason="why") + "\n")
    assert (v.score, v.label, v.reason) == (pytest.approx(score), label, "why")


@pytest.mark.parametrize(
    "text",
    ["no json", '{"claims": "x", "reason": "r"}', _verdict("maybe"), '{"claims": []}', "{bad"],
)
def test_malformed_output_raises_value_error(text: str) -> None:
    with pytest.raises(ValueError):
        parse_verdict(text)


def test_name_carries_model_and_prompt_version() -> None:
    judge = _judge(ScriptedClient())
    assert isinstance(judge, Judge)
    assert judge.name == "judge-m-judge-v1"


def test_unpriced_judge_model_stops_startup() -> None:
    with pytest.raises(PricingNotFoundError):
        ClaudeJudge(
            ScriptedClient(), COST, model="other", prompt=PROMPT, max_tokens=1, timeout_sec=60
        )


def test_judges_and_prices_one_item() -> None:
    [result] = _judge(ScriptedClient(_verdict("supported", "unsupported"))).judge_batch([ITEM])

    assert (result["trace_id"], result["score"], result["label"]) == ("a" * 32, 0.5, "HALLUCINATED")
    assert result["usage"] == {"input_tokens": 1000, "output_tokens": 100}
    assert result["cost_usd"] == pytest.approx(0.003)  # 1000×2 + 100×10 per 1M
    assert result["latency_ms"] == 50


def test_parse_failure_retries_once_and_bills_both_calls() -> None:
    client = ScriptedClient("not json", _verdict("supported"))

    [result] = _judge(client).judge_batch([ITEM])

    assert len(client.calls) == 2
    assert result["usage"] == {"input_tokens": 2000, "output_tokens": 200}
    assert result["label"] == "SUPPORTED"


def test_second_parse_failure_raises() -> None:
    with pytest.raises(JudgeParseError):
        _judge(ScriptedClient("nope", "still nope")).judge_batch([ITEM])


def test_transient_errors_are_retried_then_succeed() -> None:
    client = ScriptedClient(LLMTransientError("503"), _verdict("supported"))
    [result] = _judge(client).judge_batch([ITEM])
    assert result["score"] == 1.0


def test_permanent_error_propagates() -> None:
    with pytest.raises(LLMPermanentError):
        _judge(ScriptedClient(LLMPermanentError("400"))).judge_batch([ITEM])


def test_no_contexts_is_unverifiable_without_calling() -> None:
    client = ScriptedClient()

    [result] = _judge(client).judge_batch([{**ITEM, "contexts": []}])

    assert client.calls == []
    assert (result["label"], result["score"], result["cost_usd"]) == ("UNVERIFIABLE", 0.5, 0.0)


@pytest.mark.parametrize("size", [0, 51])
def test_batch_size_limits(size: int) -> None:
    with pytest.raises(ValueError):
        _judge(ScriptedClient()).judge_batch([ITEM] * size)
