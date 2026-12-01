"""직접 루프 원인 분석 에이전트 — ADR-007 · policies.md > 3.5 · interfaces.md > 5.6.

1. 매 LLM 호출 전에 지출 한도(policies.md 3.8)를 확인한다.
2. 도구 호출이면 상한(12회)을 확인하고 실행한 뒤 결과를 문자열 메시지로 붙인다.
3. 토큰 합이 상한(60,000)을 넘으면 즉시 폴백한다.
4. 최종 응답은 결론 JSON으로 검증하고, 실패하면 1회 다시 요청한 뒤 폴백한다.

DB에는 쓰지 않는다. 도구 호출 기록과 결과를 돌려주면 호출자(Drift Monitor)가 저장한다.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from src.agent.result import (
    MAX_CANDIDATES,
    MAX_EVIDENCE_TRACES,
    FallbackReason,
    Usage,
    build_result,
    change_label,
    rule_based,
)
from src.agent.scope import InvestigationScope
from src.agent.specs import TOOL_SPECS
from src.agent.tools import ReadOnlyTools
from src.console.params import iso
from src.console.versions.repository import ChangeDetailRow
from src.interfaces.exceptions import PlatformError
from src.interfaces.protocols import CostCalculator, LLMClient
from src.interfaces.types import LLMMessage, ToolCallResponse
from src.shared.db import utc_now
from src.shared.models.enums import McpTool
from src.worker.llm import call_with_retry

logger = logging.getLogger(__name__)

TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
_COMMENT = re.compile(r"<!--.*?-->", re.S)


def load_prompt(text: str) -> str:
    """`configs/agent/*.md` — 맨 위 HTML 주석(작성 메모)을 빼고 시스템 프롬프트로 쓴다."""
    return _COMMENT.sub("", text).strip()


@dataclass
class StepRecord:
    """`agent_steps` 1행 (api.md 13.2 `steps[]`)."""

    step_no: int
    tool_name: str
    tool_args: dict[str, Any]
    tool_result: dict[str, Any] | None
    error_message: str | None
    input_tokens: int
    output_tokens: int
    created_at: datetime

    def body(self) -> dict[str, Any]:
        return {
            "stepNo": self.step_no,
            "toolName": self.tool_name,
            "toolArgs": self.tool_args,
            "toolResult": self.tool_result,
            "errorMessage": self.error_message,
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "createdAt": iso(self.created_at),
        }


@dataclass
class Investigation:
    fallback: bool
    result: dict[str, Any]
    steps: list[StepRecord] = field(default_factory=list)

    def body(self) -> dict[str, Any]:
        return {
            "fallback": self.fallback,
            "result": self.result,
            "steps": [s.body() for s in self.steps],
        }


class ConclusionError(ValueError):
    """결론 JSON이 정해진 구조가 아니다(다시 요청할 사유)."""


def _json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`").removeprefix("json").strip()
    start, end = stripped.find("{"), stripped.rfind("}")
    if start < 0 or end < start:
        raise ConclusionError("no JSON object found")
    try:
        value = json.loads(stripped[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ConclusionError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise ConclusionError("top level must be an object")
    return value


def parse_conclusion(
    text: str, changes: Sequence[ChangeDetailRow], scope: InvestigationScope
) -> tuple[list[dict[str, Any]], str, datetime | None]:
    """결론을 검증해 (후보, 요약, 추정 시작 시각)을 돌려준다."""
    data = _json_object(text)
    raw = data.get("candidates")
    if not isinstance(raw, list) or len(raw) > MAX_CANDIDATES:
        raise ConclusionError(f"candidates must be a list of at most {MAX_CANDIDATES}")
    by_id = {c.id: c for c in changes}
    candidates: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConclusionError("each candidate must be an object")
        cid = item.get("change_id")
        if not isinstance(cid, int) or isinstance(cid, bool) or cid not in by_id:
            raise ConclusionError(f"change_id {cid!r} is not a change in the investigation scope")
        if any(c["change_id"] == cid for c in candidates):
            raise ConclusionError(f"change_id {cid} is listed twice")
        confidence = item.get("confidence")
        if not isinstance(confidence, int | float) or isinstance(confidence, bool):
            raise ConclusionError("confidence must be a number")
        if not 0.0 <= float(confidence) <= 1.0:
            raise ConclusionError("confidence must be between 0 and 1")
        evidence = item.get("evidence")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ConclusionError("evidence must be a non-empty string")
        traces = item.get("evidence_trace_ids", [])
        if (
            not isinstance(traces, list)
            or len(traces) > MAX_EVIDENCE_TRACES
            or not all(isinstance(t, str) and TRACE_ID.fullmatch(t) for t in traces)
        ):
            raise ConclusionError("evidence_trace_ids must be up to 10 trace ids (32 hex)")
        candidates.append(
            {
                "change_id": cid,
                "label": change_label(by_id[cid]),
                "confidence": round(float(confidence), 4),
                "evidence": evidence.strip(),
                "evidence_trace_ids": traces,
            }
        )
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ConclusionError("summary must be a non-empty string")
    return candidates, summary.strip(), _estimated_start(data.get("estimated_start_at"), scope)


def _estimated_start(value: Any, scope: InvestigationScope) -> datetime | None:
    """추정 시각이 없거나 조사 범위 밖이면 반영하지 않는다(정책 3.4 — 더 이를 때만 갱신)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConclusionError("estimated_start_at must be an ISO 8601 string or null")
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConclusionError("estimated_start_at must be ISO 8601") from exc
    at = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    return at if scope.contains(at) else None


@dataclass(frozen=True)
class LoopLimits:
    max_calls: int = 12  # policies.md > 2.1 — AGENT_MAX_CALLS
    max_tokens: int = 60_000  # AGENT_MAX_TOKENS
    budget_usd: Decimal = Decimal("200")  # LLM_BUDGET_USD
    max_output_tokens: int = 4096
    timeout_sec: int = 60  # policies.md > 2.1 — 채점·에이전트 60초


class AgentLoop:
    def __init__(
        self,
        llm: LLMClient,
        cost: CostCalculator,
        *,
        model: str,
        system_prompt: str,
        limits: LoopLimits,
        spent_usd: Callable[[], Awaitable[Decimal]],
        retry_sleep: Callable[[float], None] | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._llm = llm
        self._cost = cost
        self._model = model
        self._system = system_prompt
        self._limits = limits
        self._spent = spent_usd
        self._retry_sleep = retry_sleep
        self._now = now

    def _briefing(
        self, scope: InvestigationScope, detected_at: datetime, estimated_start_at: datetime
    ) -> str:
        return json.dumps(
            {
                "incident_id": str(scope.incident_id) if scope.incident_id else None,
                "metric": scope.metric,
                "detector_name": scope.detector_name,
                "detected_at": iso(detected_at),
                "estimated_start_at": iso(estimated_start_at),
                "investigation_scope": {"from": iso(scope.start), "to": iso(scope.end)},
                "limits": {"tool_calls": self._limits.max_calls},
            },
            ensure_ascii=False,
        )

    def _call(self, messages: list[LLMMessage]) -> ToolCallResponse:
        def op() -> ToolCallResponse:
            return self._llm.complete_with_tools(
                messages,
                self._model,
                TOOL_SPECS,
                self._limits.max_output_tokens,
                timeout_sec=self._limits.timeout_sec,
            )

        if self._retry_sleep is None:
            return call_with_retry(op)
        return call_with_retry(op, sleep=self._retry_sleep)

    async def run(
        self,
        tools: ReadOnlyTools,
        scope: InvestigationScope,
        *,
        detected_at: datetime,
        estimated_start_at: datetime,
        changes: Sequence[ChangeDetailRow],
    ) -> Investigation:
        usage = Usage()
        steps: list[StepRecord] = []
        messages: list[LLMMessage] = [
            {"role": "system", "content": self._system},
            {
                "role": "user",
                "content": "Incident briefing:\n"
                + self._briefing(scope, detected_at, estimated_start_at),
            },
        ]

        def fallback(reason: FallbackReason) -> Investigation:
            logger.info("investigation %s fell back: %s", scope.incident_id, reason.value)
            result = rule_based(changes, detected_at=detected_at, reason=reason, usage=usage)
            return Investigation(True, result, steps)

        retried = False
        while True:
            spent = await self._spent()
            if spent + Decimal(str(usage.cost_usd)) >= self._limits.budget_usd:
                return fallback(FallbackReason.BUDGET)
            try:
                resp = await asyncio.to_thread(self._call, list(messages))
            except PlatformError as exc:
                logger.warning("agent LLM call failed: %s", type(exc).__name__)
                return fallback(FallbackReason.LLM_ERROR)
            usage.input_tokens += resp["usage"]["input_tokens"]
            usage.output_tokens += resp["usage"]["output_tokens"]
            usage.cost_usd += self._cost.calculate(self._model, resp["usage"])
            if usage.tokens > self._limits.max_tokens:
                return fallback(FallbackReason.MAX_TOKENS)

            if resp["kind"] == "tool_use":
                name = resp["tool_name"]
                if name not in set(McpTool):
                    return fallback(FallbackReason.LLM_ERROR)
                if usage.calls >= self._limits.max_calls:
                    return fallback(FallbackReason.MAX_CALLS)
                usage.calls += 1
                args = resp["tool_args"]
                result = await tools.call(name, args)
                error = result.get("error") if "error" in result else None
                steps.append(
                    StepRecord(
                        step_no=len(steps) + 1,
                        tool_name=name,
                        tool_args=args,
                        tool_result=None if error is not None else result,
                        error_message=None if error is None else str(error),
                        input_tokens=resp["usage"]["input_tokens"],
                        output_tokens=resp["usage"]["output_tokens"],
                        created_at=self._now(),
                    )
                )
                messages.append(
                    {
                        "role": "assistant",
                        "content": f"Tool call {name} "
                        + json.dumps(args, ensure_ascii=False, default=str),
                    }
                )
                messages.append(
                    {
                        "role": "user",
                        "content": f"Tool result {name}: "
                        + json.dumps(result, ensure_ascii=False, default=str),
                    }
                )
                continue

            try:
                candidates, summary, start = parse_conclusion(resp["text"], changes, scope)
            except ConclusionError as exc:
                if retried:
                    return fallback(FallbackReason.INVALID_CONCLUSION)
                retried = True
                messages.append({"role": "assistant", "content": resp["text"] or "(empty)"})
                messages.append(
                    {
                        "role": "user",
                        "content": f"The conclusion is invalid: {exc}. "
                        "Reply again with only the JSON object in the required shape.",
                    }
                )
                continue
            result_body = build_result(
                candidates,
                summary=summary,
                estimated_start_at=start,
                fallback_reason=None,
                usage=usage,
            )
            return Investigation(False, result_body, steps)
