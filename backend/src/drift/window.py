"""시간 창 배분 — 창 배분 기준은 `traces.started_at`이다(ADR-029, policies.md > 3.4).

창은 UTC epoch 기준으로 `window_sec` 단위로 자른 반열린 구간 `[start, end)`다.
창 시작 시각은 포함하고 창 종료 시각은 다음 창에 넣는다(test-plan.md > 8.1-3).
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    @property
    def size_sec(self) -> int:
        return int((self.end - self.start).total_seconds())

    def contains(self, ts: datetime) -> bool:
        raise NotImplementedError


def window_of(ts: datetime, window_sec: int) -> Window:
    """`ts`가 속한 창. `ts`는 timezone-aware여야 한다."""
    raise NotImplementedError


def due_windows(
    now: datetime,
    window_sec: int,
    settle_sec: int,
    *,
    last_recorded_start: datetime | None,
    max_windows: int,
) -> list[Window]:
    """지금 판정할 창 목록(오래된 순).

    - `end + settle <= now`인 창만 판정한다(policies.md > 3.4 판정 시점).
    - 이미 기록된 마지막 창 이후만 고른다. 기록이 없거나 오래 비었으면 최근 `max_windows`개까지만.
    """
    raise NotImplementedError
