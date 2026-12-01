"""알림 중복 발송 억제·재시도 — PostgreSQL 필요 (`pytest -m integration`).

test-plan.md > 8.2-7 두 겹 방어, policies.md > 3.6 · 6.1. 실제 Slack 발송은 하지 않는다.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from src.drift import repository as repo
from src.drift.detectors import DetectorBinding
from src.drift.incidents import IncidentStep
from src.drift.monitor import DriftMonitor
from src.drift.notifications import NoticeOutcome, NotifyStep
from src.drift.window import Window
from src.interfaces.exceptions import NotificationPermanentError, NotificationTransientError
from src.interfaces.types import NotificationPayload
from src.shared.models import Incident, Notification
from tests.drift.factory import Factory, add_incident, add_scored_trace, add_window, factory
from tests.drift.fakes import FakeDetector

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)
NOW = T0 + timedelta(minutes=6)


class ScriptedNotifier:
    """미리 정한 결과를 순서대로 낸다. 남은 결과가 없으면 성공."""

    def __init__(self, *outcomes: Exception | None) -> None:
        self._outcomes = list(outcomes)
        self.sent: list[NotificationPayload] = []

    @property
    def channel(self) -> str:
        return "slack"

    def send(self, payload: NotificationPayload) -> None:
        self.sent.append(payload)
        outcome = self._outcomes.pop(0) if self._outcomes else None
        if outcome is not None:
            raise outcome


def notify_step(
    factory: Factory,
    notifier: ScriptedNotifier,
    sleeps: list[float] | None = None,
    cooldown_sec: int = 1800,
) -> NotifyStep:
    async def sleep(sec: float) -> None:
        (sleeps if sleeps is not None else []).append(sec)

    return NotifyStep(
        factory,
        notifier,
        cooldown_sec=cooldown_sec,
        console_base_url="http://localhost:3000",
        sleep=sleep,
        now=lambda: NOW,
    )


async def open_incident(factory: Factory, start: datetime = T0) -> repo.IncidentNotice:
    async with factory() as s, s.begin():
        wid = await add_window(s, start, is_drift=True, drift_score=0.5, mean_score=0.4)
        await add_incident(s, wid, start + W + timedelta(seconds=30))
    async with factory() as s:
        (notice,) = await repo.incidents_for_windows(s, [wid])
    return notice


async def notifications(factory: Factory) -> list[Notification]:
    async with factory() as s:
        return list(await s.scalars(select(Notification).order_by(Notification.id)))


async def test_same_incident_is_sent_once(factory: Factory) -> None:
    """8.2-7: 같은 인시던트·채널 두 번째 시도는 UNIQUE로 막히고 Webhook은 1회."""
    notice = await open_incident(factory)
    notifier = ScriptedNotifier()
    step = notify_step(factory, notifier)

    assert await step.notify(notice) == NoticeOutcome.SENT
    # 버킷이 달라 쿨다운 판정을 비켜 가도 UNIQUE가 두 번째 방어선이다
    other_bucket = notify_step(factory, notifier, cooldown_sec=60)
    assert await other_bucket.notify(notice) == NoticeOutcome.DUPLICATE

    assert len(notifier.sent) == 1
    (row,) = await notifications(factory)
    assert (row.status, row.sent_at, row.error_message) == ("SENT", NOW, None)
    assert row.payload == dict(notifier.sent[0])  # 보낸 본문 스냅샷
    assert row.dedup_key == "quality_score:fixed_threshold:2026-11-18T09:00:00+00:00"


async def test_same_dedup_key_within_cooldown_is_suppressed(factory: Factory) -> None:
    first = await open_incident(factory)
    notifier = ScriptedNotifier()
    step = notify_step(factory, notifier)
    assert await step.notify(first) == NoticeOutcome.SENT
    async with factory() as s, s.begin():  # 첫 인시던트가 닫힌 뒤 같은 버킷에 새 인시던트
        await s.execute(update(Incident).values(status="RESOLVED", resolved_at=NOW))
    second = await open_incident(factory, T0 + W)
    assert second.id != first.id

    assert await step.notify(second) == NoticeOutcome.SUPPRESSED
    assert len(notifier.sent) == 1
    assert len(await notifications(factory)) == 1


async def test_transient_failures_are_retried_with_backoff(factory: Factory) -> None:
    notice = await open_incident(factory)
    notifier = ScriptedNotifier(
        NotificationTransientError("HTTP 503"), NotificationTransientError("HTTP 429")
    )
    sleeps: list[float] = []
    assert await notify_step(factory, notifier, sleeps).notify(notice) == NoticeOutcome.SENT
    assert sleeps == [1.0, 5.0] and len(notifier.sent) == 3


async def test_gives_up_after_three_retries(factory: Factory) -> None:
    notice = await open_incident(factory)
    notifier = ScriptedNotifier(*[NotificationTransientError("HTTP 503")] * 4)
    sleeps: list[float] = []
    assert await notify_step(factory, notifier, sleeps).notify(notice) == NoticeOutcome.FAILED
    assert sleeps == [1.0, 5.0, 25.0] and len(notifier.sent) == 4
    (row,) = await notifications(factory)
    assert row.status == "FAILED" and row.sent_at is None
    assert row.error_message == "NotificationTransientError: HTTP 503"


async def test_permanent_error_is_not_retried(factory: Factory) -> None:
    notice = await open_incident(factory)
    notifier = ScriptedNotifier(NotificationPermanentError("HTTP 404"))
    sleeps: list[float] = []
    assert await notify_step(factory, notifier, sleeps).notify(notice) == NoticeOutcome.FAILED
    assert sleeps == [] and len(notifier.sent) == 1


async def test_unexpected_error_is_recorded_without_message(factory: Factory) -> None:
    notice = await open_incident(factory)
    notifier = ScriptedNotifier(RuntimeError("https://hooks.example/secret"))
    assert await notify_step(factory, notifier).notify(notice) == NoticeOutcome.FAILED
    (row,) = await notifications(factory)
    assert row.error_message == "RuntimeError"


async def test_monitor_opens_incident_then_notifies_after_commit(factory: Factory) -> None:
    """창 판정 → 인시던트 → 커밋 뒤 알림 1회."""
    async with factory() as s, s.begin():
        for i in range(12):
            await add_window(s, T0 - W * (i + 1))
        for k in range(30):
            await add_scored_trace(s, T0 + timedelta(seconds=k), stage1=0.6)
    notifier = ScriptedNotifier()
    monitor = DriftMonitor(
        factory,
        [DetectorBinding(FakeDetector(is_drift=True, score=0.5))],
        window_sec=300,
        settle_sec=30,
        on_recorded=IncidentStep(("fixed_threshold", "quality_score"), cooldown_sec=900),
        after_commit=notify_step(factory, notifier),
    )
    await monitor.evaluate(Window(T0, T0 + W))
    await monitor.evaluate(Window(T0, T0 + W))  # 이미 기록된 창 → 알림 없음

    (payload,) = notifier.sent
    assert payload["title"] == "품질 저하 감지 — quality_score"
    assert [n.status for n in await notifications(factory)] == ["SENT"]
