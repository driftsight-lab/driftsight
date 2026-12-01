"""LLM 호출 오류 분류·재시도 — interfaces.md > 5.6, policies.md > 6.1 (실제 API 호출 없음)."""

import random
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest

from src.interfaces.exceptions import LLMPermanentError, LLMRateLimitError, LLMTransientError
from src.interfaces.protocols import LLMClient
from src.worker.llm import AnthropicLLMClient, call_with_retry

REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _status(code: int) -> anthropic.APIStatusError:
    response = httpx.Response(code, request=REQUEST)
    cls = {429: anthropic.RateLimitError, 400: anthropic.BadRequestError}.get(
        code, anthropic.APIStatusError
    )
    return cls("error", response=response, body=None)


def _message(text: str = '{"claims": []}', stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking="..."),
            SimpleNamespace(type="text", text=text),
        ],
        model="claude-sonnet-5-5",
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=120, output_tokens=30),
    )


class FakeMessages:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _client(outcome: Any) -> tuple[AnthropicLLMClient, FakeMessages]:
    messages = FakeMessages(outcome)
    return AnthropicLLMClient("unused", 60, client=SimpleNamespace(messages=messages)), messages


def test_satisfies_protocol() -> None:
    assert isinstance(_client(_message())[0], LLMClient)


def test_splits_system_and_reads_text_blocks_only() -> None:
    client, fake = _client(_message('{"ok": 1}'))

    res = client.complete(
        [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
        "claude-sonnet-5-5",
        512,
        timeout_sec=30,
    )

    assert fake.kwargs["system"] == "S"
    assert fake.kwargs["messages"] == [{"role": "user", "content": "U"}]
    assert (fake.kwargs["max_tokens"], fake.kwargs["timeout"]) == (512, 30)
    assert "temperature" not in fake.kwargs
    assert (res["text"], res["model"]) == ('{"ok": 1}', "claude-sonnet-5-5")
    assert res["usage"] == {"input_tokens": 120, "output_tokens": 30}


def test_default_timeout_is_judge_timeout() -> None:
    client, fake = _client(_message())
    client.complete([{"role": "user", "content": "U"}], "m", 10)
    assert fake.kwargs["timeout"] == 60
    assert "system" not in fake.kwargs


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_status(429), LLMRateLimitError),
        (_status(500), LLMTransientError),
        (_status(529), LLMTransientError),
        (anthropic.APITimeoutError(request=REQUEST), LLMTransientError),
        (anthropic.APIConnectionError(request=REQUEST), LLMTransientError),
        (_status(400), LLMPermanentError),
        (_status(401), LLMPermanentError),
        (_status(403), LLMPermanentError),
    ],
)
def test_classifies_errors_by_status(error: Exception, expected: type[Exception]) -> None:
    client, _ = _client(error)
    with pytest.raises(expected):
        client.complete([{"role": "user", "content": "U"}], "m", 10)


def test_refusal_is_permanent() -> None:
    client, _ = _client(_message(stop_reason="refusal"))
    with pytest.raises(LLMPermanentError):
        client.complete([{"role": "user", "content": "U"}], "m", 10)


def test_retry_backs_off_1_4_16_with_jitter_then_gives_up() -> None:
    sleeps: list[float] = []

    def always_429() -> None:
        raise LLMRateLimitError("429")

    with pytest.raises(LLMRateLimitError):
        call_with_retry(always_429, sleep=sleeps.append, rng=random.Random(0))

    assert len(sleeps) == 3
    for slept, base in zip(sleeps, (1.0, 4.0, 16.0), strict=True):
        assert base * 0.8 <= slept <= base * 1.2


def test_retry_returns_after_transient_failure() -> None:
    calls = iter([LLMTransientError("503"), "ok"])

    def flaky() -> str:
        item = next(calls)
        if isinstance(item, Exception):
            raise item
        return item

    assert call_with_retry(flaky, sleep=lambda _: None) == "ok"


def test_permanent_error_is_not_retried() -> None:
    sleeps: list[float] = []

    def bad_request() -> None:
        raise LLMPermanentError("400")

    with pytest.raises(LLMPermanentError):
        call_with_retry(bad_request, sleep=sleeps.append)
    assert sleeps == []


TOOLS = [{"name": "search_traces", "description": "d", "input_schema": {"type": "object"}}]


def test_tool_use_returns_first_tool_call() -> None:
    msg = SimpleNamespace(
        content=[
            SimpleNamespace(type="text", text="찾아본다"),
            SimpleNamespace(type="tool_use", name="search_traces", input={"from": "a"}),
            SimpleNamespace(type="tool_use", name="get_judge_feedback", input={}),
        ],
        model="claude-sonnet-5-5",
        stop_reason="tool_use",
        usage=SimpleNamespace(input_tokens=200, output_tokens=40),
    )
    client, fake = _client(msg)

    res = client.complete_with_tools(
        [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], "m", TOOLS, 1024
    )

    assert fake.kwargs["tools"] == TOOLS and fake.kwargs["system"] == "S"
    assert res == {
        "kind": "tool_use",
        "tool_name": "search_traces",
        "tool_args": {"from": "a"},
        "usage": {"input_tokens": 200, "output_tokens": 40},
    }


def test_tool_final_answer_and_error_mapping() -> None:
    client, _ = _client(_message('{"candidates": []}'))
    res = client.complete_with_tools([{"role": "user", "content": "U"}], "m", TOOLS, 1024)
    assert res["kind"] == "final" and res["text"] == '{"candidates": []}'

    with pytest.raises(LLMRateLimitError):
        _client(_status(429))[0].complete_with_tools(
            [{"role": "user", "content": "U"}], "m", TOOLS, 1
        )
