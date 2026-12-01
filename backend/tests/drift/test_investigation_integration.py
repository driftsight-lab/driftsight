"""조사 위임·결과 반영·알림 (PostgreSQL 필요) — policies.md > 3.5 · 3.6 · 4(`incidents`).

에이전트 서비스 대신 가짜 클라이언트를 쓴다. 실제 LLM·Slack 호출은 없다.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from src.drift.detectors import DetectorBinding
from src.drift.incidents import IncidentStep
from src.drift.investigation import InvestigationStep
from src.drift.monitor import DriftMonitor
from src.drift.window import Window
from src.shared.models import AgentStep, Incident, Notification, VersionChange
from tests.console.dbutil import add_version
from tests.drift.factory import Factory, add_incident, add_scored_trace, add_window, factory
from tests.drift.fakes import FakeDetector
from tests.drift.test_notifications_integration import ScriptedNotifier, notify_step

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)
DETECTED = T0 + W + timedelta(seconds=30)
NOW = T0 + timedelta(minutes=6)


class FakeAgent:
    def __init__(self, reply: dict[str, Any] | Exception, before: Any = None) -> None:
        self.reply = reply
        self.before = before
        self.bodies: list[dict[str, Any]] = []

    async def investigate(self, body: dict[str, Any]) -> dict[str, Any]:
        self.bodies.append(body)
        if self.before is not None:
            await self.before()
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


async def seed(factory: Factory) -> tuple[uuid.UUID, int]:
    """트리거 창·OPEN 인시던트와 감지 전 변경 1건."""
    async with factory() as s, s.begin():
        await s.execute(VersionChange.__table__.delete())
        v1 = await add_version(s, "prompt", f"p-{uuid.uuid4().hex[:6]}")
        v2 = await add_version(s, "prompt", f"p-{uuid.uuid4().hex[:6]}")
        change = VersionChange(
            kind="prompt",
            from_version_id=v1,
            to_version_id=v2,
            source="injection",
            changed_at=T0 - timedelta(minutes=1),
        )
        s.add(change)
        wid = await add_window(s, T0, is_drift=True, drift_score=0.5, mean_score=0.4)
        incident_id = await add_incident(s, wid, DETECTED)
        await s.execute(
            update(Incident).where(Incident.id == incident_id).values(estimated_start_at=T0)
        )
        await s.flush()
        return incident_id, change.id


def step(factory: Factory, agent: Any, notifier: ScriptedNotifier | None) -> InvestigationStep:
    notify = notify_step(factory, notifier) if notifier is not None else None
    return InvestigationStep(factory, agent, notify, now=lambda: NOW)


async def incident(factory: Factory, incident_id: uuid.UUID) -> Incident:
    async with factory() as s:
        return (await s.execute(select(Incident).where(Incident.id == incident_id))).scalar_one()


async def run(inv: InvestigationStep) -> None:
    await inv.sweep()
    await inv.drain()


async def test_without_agent_rule_based_result_then_notify(factory: Factory) -> None:
    incident_id, change_id = await seed(factory)
    notifier = ScriptedNotifier()

    await run(step(factory, None, notifier))

    row = await incident(factory, incident_id)
    assert (row.status, row.agent_fallback, row.top1_version_change_id) == (
        "RESOLVED",
        True,
        change_id,
    )
    assert row.agent_result is not None
    assert row.agent_result["fallback_reason"] == "agent_unavailable"
    (payload,) = notifier.sent
    assert payload["cause_candidate"].startswith("prompt: ")
    assert "규칙 기반" in payload["evidence"]


async def test_agent_conclusion_saves_steps_and_earlier_start(factory: Factory) -> None:
    incident_id, change_id = await seed(factory)
    earlier = T0 - timedelta(minutes=2)
    agent = FakeAgent(
        {
            "fallback": False,
            "result": {
                "candidates": [
                    {
                        "rank": 1,
                        "change_id": change_id,
                        "label": "prompt: a → b",
                        "confidence": 0.9,
                        "evidence": "직후 하락",
                        "evidence_trace_ids": [],
                    }
                ],
                "summary": "s",
                "estimated_start_at": earlier.isoformat(),
                "fallback_reason": None,
                "usage": {"calls": 1, "input_tokens": 10, "output_tokens": 2, "cost_usd": 0.01},
            },
            "steps": [
                {
                    "stepNo": 1,
                    "toolName": "list_version_changes",
                    "toolArgs": {"from": "x"},
                    "toolResult": {"changes": []},
                    "errorMessage": None,
                    "inputTokens": 10,
                    "outputTokens": 2,
                    "createdAt": NOW.isoformat(),
                }
            ],
        }
    )
    notifier = ScriptedNotifier()

    await run(step(factory, agent, notifier))

    assert agent.bodies[0]["incidentId"] == str(incident_id)
    row = await incident(factory, incident_id)
    assert (row.status, row.agent_fallback, row.estimated_start_at) == ("RESOLVED", False, earlier)
    async with factory() as s:
        (saved,) = (await s.scalars(select(AgentStep))).all()
    assert (saved.step_no, saved.tool_name, saved.tool_result) == (
        1,
        "list_version_changes",
        {"changes": []},
    )
    assert notifier.sent[0]["cause_candidate"] == "prompt: a → b"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (httpx.ConnectTimeout("t"), "timeout"),
        (httpx.ConnectError("c"), "agent_unavailable"),
        (KeyError("result"), "agent_unavailable"),
    ],
)
async def test_agent_failure_falls_back(factory: Factory, error: Exception, reason: str) -> None:
    incident_id, _ = await seed(factory)
    await run(step(factory, FakeAgent(error), None))
    row = await incident(factory, incident_id)
    assert row.status == "RESOLVED" and row.agent_fallback
    assert row.agent_result is not None and row.agent_result["fallback_reason"] == reason


async def test_incident_closed_during_investigation_is_not_overwritten(factory: Factory) -> None:
    incident_id, _ = await seed(factory)

    async def auto_resolve() -> None:
        async with factory() as s, s.begin():
            await s.execute(
                update(Incident)
                .where(Incident.id == incident_id)
                .values(status="RESOLVED", resolved_at=NOW)
            )

    notifier = ScriptedNotifier()
    await run(step(factory, FakeAgent(KeyError("x"), before=auto_resolve), notifier))

    row = await incident(factory, incident_id)
    assert row.agent_result is None and notifier.sent == []


async def test_stale_investigation_is_closed_and_open_is_claimed_once(factory: Factory) -> None:
    incident_id, _ = await seed(factory)
    async with factory() as s, s.begin():
        await s.execute(
            update(Incident)
            .where(Incident.id == incident_id)
            .values(status="INVESTIGATING", updated_at=NOW - timedelta(minutes=31))
        )
    agent = FakeAgent(KeyError("unused"))

    await run(step(factory, agent, None))

    row = await incident(factory, incident_id)
    assert row.status == "RESOLVED" and row.agent_result is not None
    assert row.agent_result["fallback_reason"] == "timeout"
    assert agent.bodies == []  # 이미 INVESTIGATING이므로 다시 맡기지 않는다


async def test_monitor_opens_incident_then_investigates_and_notifies(factory: Factory) -> None:
    """창 판정 → 인시던트 → 커밋 뒤 조사 → 결과 저장 → 알림 1회."""
    async with factory() as s, s.begin():
        for i in range(12):
            await add_window(s, T0 - W * (i + 1))
        for k in range(30):
            await add_scored_trace(s, T0 + timedelta(seconds=k), stage1=0.6)
    notifier = ScriptedNotifier()
    inv = step(factory, None, notifier)
    monitor = DriftMonitor(
        factory,
        [DetectorBinding(FakeDetector(is_drift=True, score=0.5))],
        window_sec=300,
        settle_sec=30,
        on_recorded=IncidentStep(("fixed_threshold", "quality_score"), cooldown_sec=900),
        after_commit=inv,
    )
    await monitor.evaluate(Window(T0, T0 + W))
    await monitor.evaluate(Window(T0, T0 + W))  # 이미 기록된 창 → 새 조사 없음
    await inv.drain()

    (payload,) = notifier.sent
    assert payload["title"] == "품질 저하 감지 — quality_score"
    async with factory() as s:
        statuses = (await s.scalars(select(Notification.status))).all()
        incidents = (await s.scalars(select(Incident.status))).all()
    assert statuses == ["SENT"] and incidents == ["RESOLVED"]
