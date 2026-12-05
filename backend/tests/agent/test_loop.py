"""직접 루프 — 상한·폴백·결론 검증 (policies.md 3.5, 실제 LLM 호출 없음)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from src.agent.loop import (
    AgentLoop,
    ConclusionError,
    LoopLimits,
    load_prompt,
    parse_conclusion,
)
from src.agent.scope import InvestigationScope
from src.console.versions.repository import ChangeDetailRow
from src.interfaces.stubs import RecordedLLMClient
from src.interfaces.types import ToolCallResponse

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
DETECTED = T0 + timedelta(minutes=20)
TRACE = "a" * 32
SCOPE = InvestigationScope.for_incident(
    incident_id=uuid.uuid4(),
    metric="quality_score",
    detector_name="fixed_threshold",
    estimated_start_at=T0,
    now=T0 + timedelta(hours=1),
)
CHANGES = [
    ChangeDetailRow(7, "prompt", "injection", 1, "rag-qa-v1", 2, "rag-qa-v1-terse", None, None, T0),
    ChangeDetailRow(
        5, "model", "deploy", None, None, 3, "haiku", None, None, T0 - timedelta(hours=3)
    ),
]


def tool(name: str, args: dict[str, Any] | None = None, tokens: int = 100) -> ToolCallResponse:
    return {
        "kind": "tool_use",
        "tool_name": name,
        "tool_args": args or {},
        "usage": {"input_tokens": tokens, "output_tokens": 10},
    }


def final(body: dict[str, Any] | str, tokens: int = 100) -> ToolCallResponse:
    text = body if isinstance(body, str) else json.dumps(body)
    return {"kind": "final", "text": text, "usage": {"input_tokens": tokens, "output_tokens": 50}}


GOOD = {
    "candidates": [
        {
            "change_id": 7,
            "confidence": 0.82,
            "evidence": "품질 급락",
            "evidence_trace_ids": [TRACE],
        },
        {"change_id": 5, "confidence": 0.1, "evidence": "오래된 배포"},
    ],
    "summary": "프롬프트 간결화 직후 품질이 떨어졌다.",
    "estimated_start_at": "2026-12-01T09:01:00Z",
}


class FakeTools:
    def __init__(self, results: dict[str, dict[str, Any]] | None = None) -> None:
        self.results = results or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        return self.results.get(name, {"changes": []})


class FlatCost:
    pricing_version = "test"

    def calculate(
        self, model: str, usage: Any, batch_api: bool = False, cached_input_tokens: int = 0
    ) -> float:
        return (usage["input_tokens"] + usage["output_tokens"]) * 0.00001


def loop(
    responses: list[ToolCallResponse], *, spent: str = "0", **limits: Any
) -> tuple[AgentLoop, RecordedLLMClient]:
    llm = RecordedLLMClient(tool_responses=responses)

    async def spent_usd() -> Decimal:
        return Decimal(spent)

    agent = AgentLoop(
        llm,
        FlatCost(),
        model="claude-sonnet-5-5",
        system_prompt="SYSTEM",
        limits=LoopLimits(**limits),
        spent_usd=spent_usd,
        now=lambda: T0,
    )
    return agent, llm


async def run(agent: AgentLoop, tools: FakeTools | None = None) -> Any:
    return await agent.run(
        tools or FakeTools(),  # type: ignore[arg-type]
        SCOPE,
        detected_at=DETECTED,
        estimated_start_at=T0,
        changes=CHANGES,
    )


@pytest.mark.asyncio
async def test_tool_calls_then_valid_conclusion() -> None:
    tools = FakeTools({"search_traces": {"error": "requested period is outside"}})
    agent, llm = loop(
        [tool("list_version_changes", {"from": "x"}), tool("search_traces"), final(GOOD)]
    )

    out = await run(agent, tools)

    assert out.fallback is False
    assert [c["change_id"] for c in out.result["candidates"]] == [7, 5]
    assert out.result["candidates"][0]["label"] == "prompt: rag-qa-v1 → rag-qa-v1-terse"
    assert out.result["candidates"][1]["evidence_trace_ids"] == []
    assert out.result["estimated_start_at"] == "2026-12-01T09:01:00Z"
    assert out.result["usage"] == {
        "calls": 2,
        "input_tokens": 300,
        "output_tokens": 70,
        "cost_usd": 0.0037,
    }
    first, second = out.steps
    assert (first.step_no, first.tool_name, first.tool_result) == (
        1,
        "list_version_changes",
        {"changes": []},
    )
    assert second.tool_result is None and "outside" in (second.error_message or "")
    # 시스템·브리핑 + 도구 2회 왕복(4) → 세 번째 호출의 메시지 6개
    assert len(llm.calls[2]) == 6 and llm.calls[2][0] == {"role": "system", "content": "SYSTEM"}
    assert "Tool result search_traces" in llm.calls[2][-1]["content"]


@pytest.mark.asyncio
async def test_call_limit_falls_back_to_latest_change() -> None:
    agent, _ = loop([tool("search_traces"), tool("search_traces")], max_calls=1)
    out = await run(agent)
    assert out.fallback and out.result["fallback_reason"] == "max_calls"
    assert len(out.steps) == 1
    assert out.result["candidates"][0]["change_id"] == 7  # 감지 직전 변경
    assert out.result["usage"]["calls"] == 1 and out.result["usage"]["input_tokens"] == 200


@pytest.mark.asyncio
async def test_token_limit_and_budget_and_llm_error() -> None:
    agent, _ = loop([tool("search_traces", tokens=70_000)])
    assert (await run(agent)).result["fallback_reason"] == "max_tokens"

    agent, llm = loop([final(GOOD)], spent="200")
    out = await run(agent)
    assert out.result["fallback_reason"] == "budget" and llm.calls == []

    agent, _ = loop([])  # 녹화 응답 없음 → LLMPermanentError
    assert (await run(agent)).result["fallback_reason"] == "llm_error"


@pytest.mark.asyncio
async def test_invalid_conclusion_is_retried_once() -> None:
    agent, llm = loop([final("not json"), final(GOOD)])
    out = await run(agent)
    assert out.fallback is False
    assert "conclusion is invalid" in llm.calls[1][-1]["content"]

    agent, _ = loop([final("not json"), final({"candidates": [], "summary": ""})])
    out = await run(agent)
    assert out.fallback and out.result["fallback_reason"] == "invalid_conclusion"


@pytest.mark.asyncio
async def test_unknown_tool_falls_back() -> None:
    agent, _ = loop([tool("drop_table")])
    assert (await run(agent)).result["fallback_reason"] == "llm_error"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"candidates": [{"change_id": 99, "confidence": 0.5, "evidence": "e"}], "summary": "s"},
            "not a change in the investigation scope",
        ),
        (
            {"candidates": [{"change_id": 7, "confidence": 1.5, "evidence": "e"}], "summary": "s"},
            "between 0 and 1",
        ),
        (
            {
                "candidates": [
                    {
                        "change_id": 7,
                        "confidence": 0.5,
                        "evidence": "e",
                        "evidence_trace_ids": ["xyz"],
                    }
                ],
                "summary": "s",
            },
            "evidence_trace_ids",
        ),
        (
            {
                "candidates": [{"change_id": 7, "confidence": 0.5, "evidence": "e"}] * 2,
                "summary": "s",
            },
            "listed twice",
        ),
        ({"candidates": [], "summary": "s", "estimated_start_at": 3}, "ISO 8601"),
    ],
)
def test_parse_conclusion_rejects(body: dict[str, Any], message: str) -> None:
    with pytest.raises(ConclusionError, match=message):
        parse_conclusion(json.dumps(body), CHANGES, SCOPE)


def test_parse_conclusion_accepts_fenced_json_and_ignores_out_of_scope_start() -> None:
    body = {"candidates": [], "summary": "없음", "estimated_start_at": "2026-11-01T00:00:00Z"}
    candidates, summary, start = parse_conclusion(
        "```json\n" + json.dumps(body) + "\n```", CHANGES, SCOPE
    )
    assert (candidates, summary, start) == ([], "없음", None)


def test_load_prompt_drops_header_comment() -> None:
    assert load_prompt("<!--\nmemo\n-->\nYou are an agent.\n") == "You are an agent."
