"""조사 범위 — api.md > 11.3 조회 범위 · policies.md > 3.5.

도구는 `[estimated_start_at − 24시간, 조사 시작 시각)` 안만 본다. 요청 기간이 범위를
벗어나면 범위 안으로 잘라 조회하고, 겹치지 않으면 오류로 돌려준다.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from src.console.params import TimeRange

LOOKBACK = timedelta(hours=24)  # policies.md > 3.5 — 조사 대상 기간


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@dataclass(frozen=True)
class InvestigationScope:
    incident_id: uuid.UUID | None
    metric: str
    detector_name: str
    start: datetime
    end: datetime

    @classmethod
    def for_incident(
        cls,
        *,
        incident_id: uuid.UUID | None,
        metric: str,
        detector_name: str,
        estimated_start_at: datetime,
        now: datetime,
    ) -> "InvestigationScope":
        start = _utc(estimated_start_at) - LOOKBACK
        end = _utc(now)
        if start >= end:
            raise ValueError("investigation scope is empty")
        return cls(incident_id, metric, detector_name, start, end)

    @property
    def window(self) -> TimeRange:
        return TimeRange(self.start, self.end)

    def clamp(self, start: datetime, end: datetime) -> TimeRange | None:
        """요청 기간과 조사 범위의 교집합. 겹치지 않으면 `None`."""
        lo, hi = max(_utc(start), self.start), min(_utc(end), self.end)
        return TimeRange(lo, hi) if lo < hi else None

    def contains(self, at: datetime) -> bool:
        return self.start <= _utc(at) < self.end
