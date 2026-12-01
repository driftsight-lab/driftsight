"""인시던트 생성과 자동 종료 — policies.md > 3.4 · 4. 주요 상태 전이 (`incidents`).

Drift Monitor의 `on_recorded` 훅으로 창 기록과 같은 트랜잭션에서 실행한다.

- 설정된 판정기·지표 1쌍(`DRIFT_INCIDENT_DETECTOR`)의 판정만 본다. 나머지 쌍은 기록만 한다.
- 저하 판정 → `OPEN` 생성. 열린 같은 지표·판정기 인시던트가 있거나 쿨다운(15분) 안이면 건너뛴다.
- 열린 인시던트가 있고 트리거 창 이후 최근 2개 창이 모두 판정된 정상이면 `RESOLVED`.
- `DISMISSED`(운영자)·`INVESTIGATING`(에이전트)·폴백 전이는 이 모듈이 아니다.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from src.drift import repository as repo
from src.drift.metrics import DriftMetrics
from src.drift.monitor import RecordedWindow
from src.drift.settings import Pair

logger = logging.getLogger(__name__)

RECOVERY_WINDOWS = 2  # policies.md > 2.1 — 연속 2개 창 정상


@dataclass
class IncidentResult:
    opened: list[uuid.UUID] = field(default_factory=list)
    resolved: list[uuid.UUID] = field(default_factory=list)


class IncidentStep:
    def __init__(
        self,
        pair: Pair,
        *,
        cooldown_sec: int,
        metrics: DriftMetrics | None = None,
    ) -> None:
        self._pair = pair  # (detector_name, metric)
        self._cooldown = timedelta(seconds=cooldown_sec)
        self._metrics = metrics or DriftMetrics.create()

    async def __call__(self, session: AsyncSession, recorded: Sequence[RecordedWindow]) -> None:
        await self.apply(session, recorded)

    async def apply(
        self, session: AsyncSession, recorded: Sequence[RecordedWindow]
    ) -> IncidentResult:
        result = IncidentResult()
        for item in recorded:
            if item.binding.pair != self._pair:
                continue
            detector, metric = self._pair
            current = await repo.open_incident(session, metric, detector)
            if current is not None:
                if await self._recovered(session, item, current):
                    await repo.resolve_incident(session, current.id, item.record.computed_at)
                    result.resolved.append(current.id)
                    logger.info(
                        "incident %s resolved: %s windows normal", current.id, RECOVERY_WINDOWS
                    )
                continue
            if item.verdict["is_drift"]:
                opened = await self._open(session, item)
                if opened is not None:
                    result.opened.append(opened)
                    logger.info("incident %s opened by %s %s", opened, detector, metric)
        return result

    async def _open(self, session: AsyncSession, item: RecordedWindow) -> uuid.UUID | None:
        detector, metric = self._pair
        detected_at = item.record.computed_at
        if await repo.incident_detected_since(
            session, metric, detector, detected_at - self._cooldown
        ):
            logger.info("incident for %s %s suppressed by cooldown", detector, metric)
            return None
        incident_id = await repo.insert_incident(
            session,
            metric=metric,
            detector=detector,
            trigger_window_id=item.id,
            detected_at=detected_at,
            estimated_start_at=item.window.start,
        )
        if incident_id is not None:
            self._metrics.incident_created.add(1, {"metric": metric})
        return incident_id

    async def _recovered(
        self, session: AsyncSession, item: RecordedWindow, current: repo.OpenIncident
    ) -> bool:
        if item.verdict["is_drift"] or item.verdict["deferred"]:
            return False
        detector, metric = self._pair
        latest = await repo.latest_verdicts_after(
            session,
            metric=metric,
            detector=detector,
            window_sec=item.window.size_sec,
            after=current.trigger_window_start,
            limit=RECOVERY_WINDOWS,
        )
        return len(latest) == RECOVERY_WINDOWS and all(
            judged and not drift for judged, drift in latest
        )
