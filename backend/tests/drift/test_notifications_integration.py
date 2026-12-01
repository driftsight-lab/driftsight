"""알림 중복 발송 억제·재시도 — PostgreSQL 필요 (`pytest -m integration`).

test-plan.md > 8.2-7 두 겹 방어, policies.md > 3.6 · 6.1. 실제 Slack 발송은 하지 않는다.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from src.drift import repository as repo
from src.drift.notifications import NoticeOutcome, NotifyStep
from src.interfaces.exceptions import NotificationPermanentError, NotificationTransientError
from src.interfaces.types import NotificationPayload
from src.shared.models import Incident, Notification
from src.shared.models.enums import ChangeSource, VersionKind
from src.shared.version_registry import sync_versions
from src.shared.versioning import ConfigSnapshot, content_hash
from tests.drift.factory import Factory, add_incident, add_window, factory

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
        incident_id = await add_incident(s, wid, start + W + timedelta(seconds=30))
    async with factory() as s:
        notice = await repo.incident_notice(s, incident_id)
    assert notice is not None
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


async def save_console_settings(factory: Factory, enabled: bool, cooldown_minutes: int) -> None:
    """콘솔 알림 설정 저장과 같은 버전·이력(api.md > 7.2)."""
    config = {"channel": "slack", "enabled": enabled, "cooldownMinutes": cooldown_minutes}
    snap = ConfigSnapshot(
        kind=VersionKind.NOTIFICATION,
        name="notification-test",
        content_hash=content_hash(repr(sorted(config.items())).encode()),
        source_path="console:notification-settings",
        config=config,
    )
    async with factory() as s, s.begin():
        await sync_versions(s, [snap], source=ChangeSource.CONSOLE, actor="admin", now=T0)


async def test_console_disabled_skips_without_row(factory: Factory) -> None:
    """policies.md > 3.6 — enabled=false면 행도 발송도 없다."""
    notice = await open_incident(factory)
    await save_console_settings(factory, enabled=False, cooldown_minutes=30)
    notifier = ScriptedNotifier()

    assert await notify_step(factory, notifier).notify(notice) == NoticeOutcome.DISABLED
    assert notifier.sent == []
    assert await notifications(factory) == []


async def test_console_cooldown_sets_dedup_bucket(factory: Factory) -> None:
    """저장된 cooldownMinutes가 환경 변수 쿨다운 대신 버킷 길이가 된다."""
    notice = await open_incident(factory, T0 + timedelta(minutes=35))
    await save_console_settings(factory, enabled=True, cooldown_minutes=60)
    notifier = ScriptedNotifier()

    assert await notify_step(factory, notifier, cooldown_sec=1800).notify(notice) == (
        NoticeOutcome.SENT
    )
    (row,) = await notifications(factory)
    assert row.dedup_key == "quality_score:fixed_threshold:2026-11-18T09:00:00+00:00"
