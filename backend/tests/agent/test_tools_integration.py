"""조회 도구 5종을 읽기 전용 계정으로 실행 (PostgreSQL 필요) — api.md > 11 · test-plan 8.2-10."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agent.scope import InvestigationScope
from src.agent.settings import read_only_sessionmaker
from src.agent.tools import ReadOnlyTools
from src.shared.config import get_settings
from src.shared.db import create_engine
from src.shared.models import Evaluation, Trace, VersionChange
from src.shared.models.enums import EvalLabel, McpTool, RoutedReason, TraceStatus
from tests.console.dbutil import add_version
from tests.drift.factory import add_window
from tests.worker.factory import upgrade_head

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

RO_PASSWORD = "agent-tools-it-dummy"  # 임시 컨테이너용 더미
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
RANGE = {"from": "2026-12-01T08:00:00Z", "to": "2026-12-01T11:00:00Z"}


def _ro_dsn() -> str:
    base = urlsplit(get_settings().database_url.get_secret_value())
    netloc = f"driftsight_ro:{RO_PASSWORD}@{base.hostname}:{base.port}"
    return urlunsplit((base.scheme, netloc, base.path, "", ""))


async def _trace(
    s: AsyncSession,
    started_at: datetime,
    *,
    prompt: int,
    model: int,
    retrieval: int,
    stage1: float,
    label: str,
) -> str:
    trace = Trace(
        trace_id=uuid.uuid4().hex,
        service_name="rag",
        question="질문 " + "q" * 400,
        answer="응답 " + "a" * 400,
        contexts=[],
        provider="anthropic",
        model_name="claude-haiku-4-5",
        prompt_version_id=prompt,
        model_version_id=model,
        retrieval_version_id=retrieval,
        input_tokens=1,
        output_tokens=1,
        cost_usd=Decimal("0"),
        latency_ms=10,
        status=TraceStatus.OK,
        started_at=started_at,
        ended_at=started_at + timedelta(milliseconds=10),
        created_at=started_at,
    )
    s.add(trace)
    await s.flush()
    s.add(
        Evaluation(
            trace_pk=trace.id,
            stage=1,
            evaluator_key="test-stage1",
            score=Decimal(str(stage1)),
            label=label,
            hallucination_spans=[{"start": 0, "end": 2, "text": "응답"}],
            routed_reason=RoutedReason.THRESHOLD.value,
            reason_text=None,
            judge_prompt_version_id=None,
            input_tokens=None,
            output_tokens=None,
            cost_usd=Decimal("0"),
            latency_ms=1,
            created_at=started_at + timedelta(seconds=1),
        )
    )
    await s.flush()
    return trace.trace_id


@pytest_asyncio.fixture
async def seeded() -> AsyncIterator[dict[str, object]]:
    get_settings.cache_clear()
    upgrade_head()
    engine = create_engine(get_settings())
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE notifications, agent_steps, incidents, quality_windows, evaluations, "
                "eval_jobs, spans, traces, version_changes, versions RESTART IDENTITY CASCADE"
            )
        )
        # 테스트 준비 — 마이그레이션이 만든 역할에 로그인만 허용한다(권한은 그대로)
        await conn.execute(text(f"ALTER ROLE driftsight_ro LOGIN PASSWORD '{RO_PASSWORD}'"))
    ids: dict[str, object] = {}
    async with async_sessionmaker(engine)() as s, s.begin():
        p1 = await add_version(s, "prompt", "rag-qa-v1")
        p2 = await add_version(s, "prompt", "rag-qa-v1-terse")
        m1 = await add_version(s, "model", "haiku")
        r1 = await add_version(s, "retrieval", "rag-retrieval-v1")
        s.add(
            VersionChange(
                kind="prompt",
                from_version_id=p1,
                to_version_id=p2,
                source="injection",
                actor="SCN-001",
                changed_at=T0,
            )
        )
        s.add(
            VersionChange(
                kind="model",
                from_version_id=None,
                to_version_id=m1,
                source="deploy",
                changed_at=T0 - timedelta(days=3),
            )
        )
        ids["old"] = await _trace(
            s,
            T0 - timedelta(minutes=30),
            prompt=p1,
            model=m1,
            retrieval=r1,
            stage1=0.1,
            label=EvalLabel.SUPPORTED.value,
        )
        ids["bad"] = await _trace(
            s,
            T0 + timedelta(minutes=10),
            prompt=p2,
            model=m1,
            retrieval=r1,
            stage1=0.9,
            label=EvalLabel.HALLUCINATED.value,
        )
        ids["ancient"] = await _trace(
            s,
            T0 - timedelta(days=2),
            prompt=p1,
            model=m1,
            retrieval=r1,
            stage1=0.2,
            label=EvalLabel.SUPPORTED.value,
        )
        await add_window(s, T0, is_drift=True, drift_score=0.4, mean_score=0.3)
        await add_window(s, T0 - timedelta(minutes=5), mean_score=0.9)
        ids.update(p1=p1, p2=p2, m1=m1)
    await engine.dispose()

    ro = read_only_sessionmaker(_ro_dsn())
    scope = InvestigationScope.for_incident(
        incident_id=uuid.uuid4(),
        metric="quality_score",
        detector_name="fixed_threshold",
        estimated_start_at=T0,
        now=T0 + timedelta(hours=1),
    )
    ids["tools"] = ReadOnlyTools(ro, scope, window_size_sec=300)
    ids["ro"] = ro
    yield ids
    bind = ro.kw["bind"]
    await bind.dispose()


def _tools(seeded: dict[str, object]) -> ReadOnlyTools:
    tools = seeded["tools"]
    assert isinstance(tools, ReadOnlyTools)
    return tools


async def test_list_version_changes_is_clamped_to_scope(seeded: dict[str, object]) -> None:
    out = await _tools(seeded).call(McpTool.LIST_VERSION_CHANGES, RANGE)
    assert [c["toVersion"]["name"] for c in out["changes"]] == ["rag-qa-v1-terse"]
    assert out["scope"] == {"from": "2026-12-01T08:00:00Z", "to": "2026-12-01T10:00:00Z"}
    wide = await _tools(seeded).call(
        McpTool.LIST_VERSION_CHANGES, {"from": "2026-11-01T00:00:00Z", "to": RANGE["to"]}
    )
    # 3일 전 배포는 조사 범위(직전 24시간) 밖
    assert [c["kind"] for c in wide["changes"]] == ["prompt"]


async def test_quality_timeseries_defaults_to_incident_detector(
    seeded: dict[str, object],
) -> None:
    out = await _tools(seeded).call(
        McpTool.GET_QUALITY_TIMESERIES, {"metric": "quality_score", **RANGE}
    )
    assert out["detectorName"] == "fixed_threshold" and out["windowSizeSec"] == 300
    assert [(p["value"], p["isDrift"]) for p in out["points"]] == [(0.9, False), (0.3, True)]


async def test_compare_versions_uses_console_aggregation(seeded: dict[str, object]) -> None:
    out = await _tools(seeded).call(
        McpTool.COMPARE_VERSIONS,
        {"kind": "prompt", "versionIdA": seeded["p1"], "versionIdB": seeded["p2"]},
    )
    assert out["a"]["sampleCount"] == 1 and out["b"]["sampleCount"] == 1  # 2일 전 건 제외
    missing = await _tools(seeded).call(
        McpTool.COMPARE_VERSIONS, {"kind": "prompt", "versionIdA": 999, "versionIdB": 1}
    )
    assert missing == {"error": "VERSION_NOT_FOUND"}


async def test_search_traces_filters_and_cuts_body(seeded: dict[str, object]) -> None:
    out = await _tools(seeded).call(
        McpTool.SEARCH_TRACES, {**RANGE, "minScore": 0.5, "label": "HALLUCINATED"}
    )
    assert [t["traceId"] for t in out["traces"]] == [seeded["bad"]]
    assert len(out["traces"][0]["questionPreview"]) == 300
    by_model = await _tools(seeded).call(
        McpTool.SEARCH_TRACES, {**RANGE, "versionId": seeded["m1"]}
    )
    assert by_model["totalElements"] == 2
    by_prompt = await _tools(seeded).call(
        McpTool.SEARCH_TRACES, {**RANGE, "versionId": seeded["p1"]}
    )
    assert [t["traceId"] for t in by_prompt["traces"]] == [seeded["old"]]


async def test_judge_feedback_and_scope_guard(seeded: dict[str, object]) -> None:
    out = await _tools(seeded).call(McpTool.GET_JUDGE_FEEDBACK, {"traceId": seeded["bad"]})
    assert out["evaluations"][0]["label"] == "HALLUCINATED"
    assert out["evaluations"][0]["spans"] == [{"start": 0, "end": 2, "text": "응답"}]
    assert len(out["answerPreview"]) == 300
    outside = await _tools(seeded).call(McpTool.GET_JUDGE_FEEDBACK, {"traceId": seeded["ancient"]})
    assert outside == {"error": "trace is outside the investigation scope"}
    unknown = await _tools(seeded).call(McpTool.GET_JUDGE_FEEDBACK, {"traceId": "0" * 32})
    assert unknown == {"error": "trace not found"}


async def test_tool_session_cannot_write(seeded: dict[str, object]) -> None:
    """8.2-10 — 도구 세션은 DB가 쓰기를 거부한다."""
    ro = seeded["ro"]
    assert isinstance(ro, async_sessionmaker)
    async with ro() as s:
        assert await s.scalar(text("SELECT count(*) FROM traces")) == 3
        with pytest.raises(DBAPIError, match="permission denied"):
            await s.execute(text("UPDATE incidents SET status = 'RESOLVED'"))
    async with ro() as s:
        with pytest.raises(DBAPIError, match="permission denied"):
            await s.execute(
                text(
                    "INSERT INTO agent_steps "
                    "(incident_id, step_no, tool_name, tool_args, created_at) "
                    "VALUES (gen_random_uuid(), 1, 'search_traces', '{}', now())"
                )
            )
