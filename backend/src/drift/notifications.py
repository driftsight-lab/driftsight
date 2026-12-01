"""인시던트 알림 — 중복 발송 억제와 재시도 (policies.md > 3.6 · 4(`notifications`) · 6.1).

Drift Monitor의 `after_commit` 훅으로 인시던트가 커밋된 뒤 실행한다.

1. 같은 `dedup_key`로 쿨다운 안에 만든 알림이 있으면 억제한다(행을 만들지 않음).
2. `PENDING` 행과 본문 스냅샷을 먼저 커밋한다. `uq_notifications_incident_channel`에 막히면
   이미 다른 실행이 맡은 것이므로 발송하지 않는다(8.2-7 두 번째 방어).
3. 발송하고 재시도 대상 실패는 1s → 5s → 25s 간격으로 3회까지 다시 보낸다.
4. 결과를 `SENT`·`FAILED`로 갱신한다. 최종 실패도 예외를 올리지 않는다.
"""

import asyncio
import logging
import math
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.drift import repository as repo
from src.drift.metrics import DriftMetrics
from src.drift.monitor import RecordedWindow
from src.interfaces.exceptions import PlatformError
from src.interfaces.protocols import Notifier
from src.interfaces.types import NotificationPayload
from src.shared.db import utc_now
from src.shared.models.enums import QualityMetric

logger = logging.getLogger(__name__)

SLACK_BACKOFF_SEC = (1.0, 5.0, 25.0)  # policies.md > 6.1 Slack Webhook — 재시도 3회


class NoticeOutcome(StrEnum):
    SENT = "SENT"
    FAILED = "FAILED"
    SUPPRESSED = "SUPPRESSED"  # dedup_key 쿨다운 안
    DUPLICATE = "DUPLICATE"  # 같은 인시던트·채널 알림이 이미 있음


def dedup_key(metric: str, detector: str, detected_at: datetime, cooldown_sec: int) -> str:
    """`{metric}:{detector}:{버킷 시작}` — 버킷 길이 = 알림 쿨다운(policies.md > 3.6)."""
    epoch = math.floor(detected_at.timestamp())
    bucket = datetime.fromtimestamp(epoch - epoch % cooldown_sec, UTC)
    return f"{metric}:{detector}:{bucket.isoformat()}"


def build_payload(
    notice: repo.IncidentNotice, console_base_url: str, key: str
) -> NotificationPayload:
    """하락 시점·판정 근거·콘솔 링크. 원인 후보는 분석 결과가 생기기 전이라 비운다."""
    value = (
        notice.mean_score
        if notice.metric == QualityMetric.QUALITY_SCORE
        else notice.hallucination_rate
    )
    shown = "-" if value is None else f"{float(value):.4f}"
    delta = "-" if notice.drift_score is None else f"{float(notice.drift_score):+.4f}"
    threshold = (notice.detector_config or {}).get("threshold")
    evidence = f"판정기 {notice.detector_name}, 기준 대비 악화 폭 {delta}"
    if threshold is not None:
        evidence += f" (임계값 {threshold})"
    return {
        "title": f"품질 저하 감지 — {notice.metric}",
        "summary": (
            f"{notice.window_start:%Y-%m-%d %H:%M} UTC 시작 창에서 {notice.metric} {shown}"
        ),
        "evidence": evidence,
        "console_url": f"{console_base_url.rstrip('/')}/incidents?id={notice.id}",
        "dedup_key": key,
    }


class NotifyStep:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        notifier: Notifier,
        *,
        cooldown_sec: int,
        console_base_url: str,
        metrics: DriftMetrics | None = None,
        backoff_sec: Sequence[float] = SLACK_BACKOFF_SEC,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._notifier = notifier
        self._cooldown = cooldown_sec
        self._console = console_base_url
        self._metrics = metrics or DriftMetrics.create()
        self._backoff = tuple(backoff_sec)
        self._sleep = sleep
        self._now = now

    async def __call__(self, recorded: Sequence[RecordedWindow]) -> None:
        """이번 판정으로 열린 인시던트(트리거 창이 이번 기록)마다 알린다."""
        async with self._sessionmaker() as session:
            notices = await repo.incidents_for_windows(session, [r.id for r in recorded])
        for notice in notices:
            await self.notify(notice)

    async def notify(self, notice: repo.IncidentNotice) -> NoticeOutcome:
        channel = str(self._notifier.channel)
        key = dedup_key(notice.metric, notice.detector_name, notice.detected_at, self._cooldown)
        payload = build_payload(notice, self._console, key)
        claimed = await self._claim(notice.id, channel, key, payload)
        if isinstance(claimed, NoticeOutcome):
            logger.info("notification for incident %s %s", notice.id, claimed.value.lower())
            return claimed

        error = await self._send(payload)
        async with self._sessionmaker() as session, session.begin():
            await repo.finish_notification(
                session, claimed, sent=error is None, at=self._now(), error=error
            )
        outcome = NoticeOutcome.SENT if error is None else NoticeOutcome.FAILED
        self._metrics.notification_sent.add(1, {"channel": channel, "status": outcome.value})
        if error is not None:
            logger.warning("notification for incident %s failed: %s", notice.id, error)
        return outcome

    async def _claim(
        self, incident_id: uuid.UUID, channel: str, key: str, payload: NotificationPayload
    ) -> int | NoticeOutcome:
        now = self._now()
        async with self._sessionmaker() as session, session.begin():
            if await repo.notification_since(session, key, now - timedelta(seconds=self._cooldown)):
                return NoticeOutcome.SUPPRESSED
            row_id = await repo.insert_notification(
                session,
                incident_id=incident_id,
                channel=channel,
                dedup_key=key,
                payload=dict(payload),
                at=now,
            )
        return NoticeOutcome.DUPLICATE if row_id is None else row_id

    async def _send(self, payload: NotificationPayload) -> str | None:
        """성공이면 `None`, 최종 실패면 기록할 사유(상태 코드·예외 종류)."""
        delays = iter(self._backoff)
        while True:
            try:
                await asyncio.to_thread(self._notifier.send, payload)
                return None
            except PlatformError as exc:
                reason = f"{type(exc).__name__}: {exc}"
                delay = next(delays, None) if exc.retryable else None
            except Exception as exc:  # 구현체 버그도 흐름을 막지 않는다
                reason = type(exc).__name__
                delay = None
            if delay is None:
                return reason
            await self._sleep(delay)
