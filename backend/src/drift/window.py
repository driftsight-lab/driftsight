"""시간 창 배분 — 창 배분 기준은 `traces.started_at`이다(ADR-029, policies.md > 3.4).

창은 UTC epoch 기준으로 `window_sec` 단위로 자른 반열린 구간 `[start, end)`다.
창 시작 시각은 포함하고 창 종료 시각은 다음 창에 넣는다(test-plan.md > 8.1-3).
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    @property
    def size_sec(self) -> int:
        return int((self.end - self.start).total_seconds())

    def contains(self, ts: datetime) -> bool:
        return self.start <= ts < self.end


def window_of(ts: datetime, window_sec: int) -> Window:
    """`ts`가 속한 창. `ts`는 timezone-aware여야 한다."""
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware (UTC)")
    if window_sec <= 0:
        raise ValueError("window_sec must be > 0")
    epoch = math.floor(ts.timestamp())
    start = datetime.fromtimestamp(epoch - epoch % window_sec, UTC)
    return Window(start, start + timedelta(seconds=window_sec))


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
    size = timedelta(seconds=window_sec)
    # now - settle이 속한 창의 시작 = 판정 가능한 마지막 창의 끝
    last_end = window_of(now - timedelta(seconds=settle_sec), window_sec).start
    first_start = last_end - size * max_windows
    if last_recorded_start is not None:
        first_start = max(first_start, last_recorded_start + size)
    windows: list[Window] = []
    start = first_start
    while start + size <= last_end:
        windows.append(Window(start, start + size))
        start += size
    return windows
