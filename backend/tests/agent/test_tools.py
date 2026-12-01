"""조회 도구 — 입력 검증·조사 범위·크기 상한·오류 반환 (api.md > 11.2 · 11.3)."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from src.agent.scope import LOOKBACK, InvestigationScope
from src.agent.specs import TOOL_SPECS
from src.agent.tools import MAX_RESULT_BYTES, ReadOnlyTools, fit
from src.shared.models.enums import McpTool

API_MD = Path(__file__).resolve().parents[3] / "docs" / "specs" / "api.md"
START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
NOW = START + timedelta(hours=2)


def scope() -> InvestigationScope:
    return InvestigationScope.for_incident(
        incident_id=uuid.uuid4(),
        metric="quality_score",
        detector_name="fixed_threshold",
        estimated_start_at=START,
        now=NOW,
    )


class _NoQuery:
    """세션을 열기만 하고 조회하면 실패한다 — 검증 단계에서 끝나는지 확인용."""

    def __call__(self) -> "_NoQuery":
        return self

    async def __aenter__(self) -> Any:
        return object()

    async def __aexit__(self, *exc: object) -> None:
        return None


def tools() -> ReadOnlyTools:
    return ReadOnlyTools(_NoQuery(), scope(), window_size_sec=300)  # type: ignore[arg-type]


def test_scope_bounds_and_clamp() -> None:
    s = scope()
    assert s.start == START - LOOKBACK and s.end == NOW
    clamped = s.clamp(START - timedelta(days=3), NOW + timedelta(days=1))
    assert clamped is not None and (clamped.start, clamped.end) == (s.start, s.end)
    assert s.clamp(NOW, NOW + timedelta(hours=1)) is None
    assert s.contains(START) and not s.contains(NOW)


def test_specs_match_enum_and_document() -> None:
    names = [s["name"] for s in TOOL_SPECS]
    assert names == [t.value for t in McpTool]
    doc = API_MD.read_text(encoding="utf-8")
    for spec in TOOL_SPECS:
        pattern = '"name": "' + spec["name"] + r'".*?"required": (\[[^\]]*\])'
        block = re.search(pattern, doc, re.S)
        assert block is not None, spec["name"]
        assert json.loads(block.group(1)) == spec["input_schema"]["required"]


@pytest.mark.asyncio
async def test_unknown_tool_and_invalid_args_return_error() -> None:
    t = tools()
    assert (await t.call("drop_table", {}))["error"].startswith("unknown tool")
    bad = await t.call(McpTool.SEARCH_TRACES, {"from": "2026-12-01T09:00:00Z"})
    assert "invalid arguments" in bad["error"] and "to" in bad["error"]
    extra = await t.call(
        McpTool.LIST_VERSION_CHANGES,
        {"from": "2026-12-01T09:00:00Z", "to": "2026-12-01T10:00:00Z", "sql": "x"},
    )
    assert "invalid arguments" in extra["error"]
    limit = await t.call(
        McpTool.SEARCH_TRACES,
        {"from": "2026-12-01T09:00:00Z", "to": "2026-12-01T10:00:00Z", "limit": 21},
    )
    assert "limit" in limit["error"]


@pytest.mark.asyncio
async def test_out_of_scope_period_returns_error_without_db() -> None:
    result = await tools().call(
        McpTool.LIST_VERSION_CHANGES,
        {"from": "2026-12-05T00:00:00Z", "to": "2026-12-06T00:00:00Z"},
    )
    assert "outside the investigation scope" in result["error"]


@pytest.mark.asyncio
async def test_compare_needs_both_bounds_and_trace_id_format() -> None:
    t = tools()
    half = await t.call(
        McpTool.COMPARE_VERSIONS,
        {"kind": "prompt", "versionIdA": 1, "versionIdB": 2, "from": "2026-12-01T09:00:00Z"},
    )
    assert half["error"] == "from and to must be given together"
    assert (
        "32 lowercase hex"
        in (await t.call(McpTool.GET_JUDGE_FEEDBACK, {"traceId": "nope"}))["error"]
    )


def test_fit_trims_list_tail_and_marks_truncated() -> None:
    big = {"scope": {}, "traces": [{"text": "x" * 1000, "i": i} for i in range(100)]}
    out = fit(big)
    size = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    assert out["truncated"] is True and size <= MAX_RESULT_BYTES
    kept = [t["i"] for t in out["traces"]]
    assert kept == list(range(len(kept))) and 0 < len(kept) < 100
    small = {"changes": [1, 2]}
    assert fit(small) is small


def test_fit_without_list_reports_error() -> None:
    assert fit({"blob": "y" * (MAX_RESULT_BYTES + 1)}) == {"error": "result exceeds 32KB"}
