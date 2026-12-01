"""LLM 호출(2단계 채점·원인 분석 에이전트) — interfaces.md > 5.6 LLMClient, policies.md > 6.1.

- `AnthropicLLMClient`는 재시도하지 않는다. 오류를 상태 코드 기준으로 분류해 올리기만 한다
- 재시도는 호출자가 `call_with_retry`로 한다: 429·5xx·타임아웃·연결 오류만 3회,
  1s → 4s → 16s (지터 ±20%)
- `temperature`는 보내지 않는다. 현행 모델은 기본값 외 샘플링 값을 받지 않는다
- 응답이 `refusal`로 끝나면 재시도해도 같으므로 `LLMPermanentError`로 올린다
"""

import random
import time
from collections.abc import Callable, Sequence
from typing import Any

from src.interfaces.exceptions import LLMPermanentError, LLMRateLimitError, LLMTransientError
from src.interfaces.types import LLMMessage, LLMResponse, TokenUsage, ToolCallResponse

LLM_RETRY_DELAYS_SECONDS: tuple[float, ...] = (1.0, 4.0, 16.0)
LLM_RETRY_JITTER = 0.2


def call_with_retry[T](
    operation: Callable[[], T],
    *,
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
) -> T:
    """재시도 가능 오류(`LLMRateLimitError`·`LLMTransientError`)만 백오프 후 다시 호출한다."""
    jitter = rng or random.Random()
    for delay in (*LLM_RETRY_DELAYS_SECONDS, None):
        try:
            return operation()
        except (LLMRateLimitError, LLMTransientError):
            if delay is None:
                raise
            sleep(delay * (1 + jitter.uniform(-LLM_RETRY_JITTER, LLM_RETRY_JITTER)))
    raise AssertionError("unreachable")  # pragma: no cover


class AnthropicLLMClient:
    """Anthropic Messages API. SDK 자체 재시도는 끈다(`max_retries=0`)."""

    def __init__(self, api_key: str, timeout_seconds: int, client: Any | None = None) -> None:
        import anthropic

        self._anthropic = anthropic
        self._timeout = timeout_seconds
        self._client = client or anthropic.Anthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=0
        )

    def _request(
        self, messages: Sequence[LLMMessage], model: str, max_tokens: int, timeout_sec: int | None
    ) -> dict[str, Any]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [
            {"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"
        ]
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": turns,
            "timeout": timeout_sec or self._timeout,
        }
        if system:
            kwargs["system"] = system
        return kwargs

    def _create(self, kwargs: dict[str, Any]) -> Any:
        a = self._anthropic
        try:
            msg = self._client.messages.create(**kwargs)
        except a.RateLimitError as exc:
            raise LLMRateLimitError("HTTP 429") from exc
        except (a.APITimeoutError, a.APIConnectionError) as exc:
            raise LLMTransientError(type(exc).__name__) from exc
        except a.APIStatusError as exc:
            if exc.status_code >= 500:
                raise LLMTransientError(f"HTTP {exc.status_code}") from exc
            raise LLMPermanentError(f"HTTP {exc.status_code}") from exc
        if msg.stop_reason == "refusal":
            raise LLMPermanentError("model refused the request")
        return msg

    @staticmethod
    def _text(msg: Any) -> str:
        return "".join(getattr(b, "text", "") for b in msg.content if b.type == "text")

    @staticmethod
    def _usage(msg: Any) -> TokenUsage:
        return {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}

    def complete(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        max_tokens: int,
        temperature: float = 0.0,
        timeout_sec: int | None = None,
    ) -> LLMResponse:
        started = time.monotonic()
        msg = self._create(self._request(messages, model, max_tokens, timeout_sec))
        return {
            "text": self._text(msg),
            "model": msg.model,
            "usage": self._usage(msg),
            "latency_ms": int((time.monotonic() - started) * 1000),
        }

    def complete_with_tools(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        tools: Sequence[dict[str, Any]],
        max_tokens: int,
        timeout_sec: int | None = None,
    ) -> ToolCallResponse:
        """원인 분석 에이전트 루프 전용. 도구 호출이 여럿이면 첫 호출만 돌려준다(5.6)."""
        kwargs = self._request(messages, model, max_tokens, timeout_sec)
        kwargs["tools"] = [
            {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
            for t in tools
        ]
        msg = self._create(kwargs)
        usage = self._usage(msg)
        for block in msg.content:
            if block.type == "tool_use":
                return {
                    "kind": "tool_use",
                    "tool_name": block.name,
                    "tool_args": dict(block.input or {}),
                    "usage": usage,
                }
        return {"kind": "final", "text": self._text(msg), "usage": usage}
