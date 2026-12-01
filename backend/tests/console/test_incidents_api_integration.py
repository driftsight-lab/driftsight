"""인시던트 API 요청·응답 (PostgreSQL 필요) — api.md 5.2 · 5.3 · 5.4."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.shared.models import AgentStep, Incident, Notification, VersionChange
from tests.console.dbutil import add_version, console_client, fresh_engine, login, seed_admin
from tests.drift.factory import add_incident, add_window

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)
RANGE = {"from": "2026-12-01T08:00:00Z", "to": "2026-12-01T12:00:00Z"}
RESULT = {
    "candidates": [
        {
            "rank": 1,
            "change_id": 0,
            "label": "prompt: v1 → v2",
            "confidence": 0.8,
            "evidence": "직후 하락",
            "evidence_trace_ids": ["a" * 32],
        },
    ],
    "summary": "프롬프트 변경이 원인",
    "estimated_start_at": None,
    "fallback_reason": None,
    "usage": {"calls": 1, "input_tokens": 10, "output_tokens": 2, "cost_usd": 0.01},
}


@pytest_asyncio.fixture
async def seeded() -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, uuid.UUID]]]:
    engine: AsyncEngine = await fresh_engine()
    await seed_admin(engine)
    ids: dict[str, uuid.UUID] = {}
    async with async_sessionmaker(engine)() as s, s.begin():
        v1 = await add_version(s, "prompt", "v1")
        v2 = await add_version(s, "prompt", "v2")
        change = VersionChange(
            kind="prompt",
            from_version_id=v1,
            to_version_id=v2,
            source="injection",
            changed_at=T0 - timedelta(minutes=1),
        )
        s.add(change)
        await s.flush()
        await add_window(s, T0 - W, mean_score=0.9)
        trigger = await add_window(s, T0, is_drift=True, drift_score=0.5, mean_score=0.4)
        resolved = await add_incident(s, trigger, T0 + W + timedelta(seconds=30))
        result = {**RESULT, "candidates": [{**RESULT["candidates"][0], "change_id": change.id}]}  # type: ignore[index]
        incident = await s.get(Incident, resolved)
        assert incident is not None
        incident.status, incident.estimated_start_at = "RESOLVED", T0
        incident.agent_result, incident.top1_version_change_id = result, change.id
        incident.resolved_at = T0 + timedelta(minutes=8)
        s.add(
            AgentStep(
                incident_id=resolved,
                step_no=1,
                tool_name="list_version_changes",
                tool_args={"from": "x"},
                tool_result={"changes": []},
                error_message=None,
                input_tokens=10,
                output_tokens=2,
                created_at=T0,
            )
        )
        s.add(
            Notification(
                incident_id=resolved,
                channel="slack",
                dedup_key="k",
                status="SENT",
                payload={},
                sent_at=T0 + timedelta(minutes=9),
                created_at=T0,
            )
        )
        other = await add_window(s, T0, metric="hallucination_rate", is_drift=True)
        ids["open"] = await add_incident(
            s, other, T0 + timedelta(hours=1), metric="hallucination_rate"
        )
        ids["resolved"] = resolved
    async with console_client(engine) as c:
        await login(c)
        yield c, ids
    await engine.dispose()


async def test_list_filters_status_and_metric(
    seeded: tuple[httpx.AsyncClient, dict[str, uuid.UUID]],
) -> None:
    client, ids = seeded
    data = (await client.get("/api/v1/incidents", params=RANGE)).json()["data"]
    assert [i["incidentId"] for i in data["content"]] == [str(ids["open"]), str(ids["resolved"])]
    first = data["content"][1]
    assert first["top1Summary"] == "prompt: v1 → v2" and first["agentFallback"] is False
    assert data["content"][0]["top1Summary"] is None

    multi = await client.get(
        "/api/v1/incidents", params=[*RANGE.items(), ("status", "OPEN"), ("status", "RESOLVED")]
    )
    assert multi.json()["data"]["totalElements"] == 2
    only = await client.get("/api/v1/incidents", params={**RANGE, "metric": "quality_score"})
    assert only.json()["data"]["totalElements"] == 1
    bad = await client.get("/api/v1/incidents", params={**RANGE, "status": "CLOSED"})
    assert bad.status_code == 400


async def test_detail_has_timeline_changes_candidates_and_steps(
    seeded: tuple[httpx.AsyncClient, dict[str, uuid.UUID]],
) -> None:
    client, ids = seeded
    resp = await client.get(f"/api/v1/incidents/{ids['resolved']}")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert [(p["value"], p["isDrift"]) for p in data["timeline"]] == [(0.9, False), (0.4, True)]
    assert [c["kind"] for c in data["changes"]] == ["prompt"]
    (cand,) = data["causeCandidates"]
    assert (cand["rank"], cand["label"], cand["evidenceTraceIds"]) == (
        1,
        "prompt: v1 → v2",
        ["a" * 32],
    )
    assert cand["changeId"] == data["changes"][0]["changeId"]
    (step,) = data["investigation"]
    assert step["resultSummary"] == {"changes": []} and step["usage"]["inputTokens"] == 10
    assert data["notifications"] == [
        {"channel": "slack", "status": "SENT", "sentAt": "2026-12-01T09:09:00Z"}
    ]
    assert data["agentSummary"] == "프롬프트 변경이 원인" and data["fallbackReason"] is None

    missing = await client.get(f"/api/v1/incidents/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "INCIDENT_NOT_FOUND"


async def test_dismiss_open_once_then_conflict(
    seeded: tuple[httpx.AsyncClient, dict[str, uuid.UUID]],
) -> None:
    client, ids = seeded
    url = f"/api/v1/incidents/{ids['open']}"
    resp = await client.patch(url, json={"status": "DISMISSED", "note": "표본 부족"})
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "DISMISSED"

    again = await client.patch(url, json={"status": "DISMISSED"})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "INCIDENT_ALREADY_CLOSED"
    closed = await client.patch(
        f"/api/v1/incidents/{ids['resolved']}", json={"status": "DISMISSED"}
    )
    assert closed.status_code == 409
    assert (await client.patch(url, json={"status": "RESOLVED"})).status_code == 400
    assert (
        await client.patch(f"/api/v1/incidents/{uuid.uuid4()}", json={"status": "DISMISSED"})
    ).status_code == 404

    dismissed = await client.get("/api/v1/incidents", params={**RANGE, "status": "DISMISSED"})
    assert dismissed.json()["data"]["totalElements"] == 1  # 오탐 횟수


async def test_requires_login(seeded: tuple[httpx.AsyncClient, dict[str, uuid.UUID]]) -> None:
    client, ids = seeded
    client.cookies.clear()
    assert (await client.get("/api/v1/incidents", params=RANGE)).status_code == 401
    resp = await client.patch(f"/api/v1/incidents/{ids['open']}", json={"status": "DISMISSED"})
    assert resp.status_code == 401
