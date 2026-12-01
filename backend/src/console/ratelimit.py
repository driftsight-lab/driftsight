"""애플리케이션 메모리 요청 한도 — api.md > 0.8, policies.md > 1.1.

서버 한 대·계정 하나 전제라 공유 저장소를 두지 않는다(policies.md 미결 P-6).
재기동하면 카운터가 초기화된다.
"""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class SlidingWindowLimiter:
    """키별로 최근 `window_seconds` 안의 사건 수를 센다."""

    limit: int
    window_seconds: float
    clock: Callable[[], float] = time.monotonic
    _events: dict[str, deque[float]] = field(default_factory=dict)

    def _prune(self, key: str, now: float) -> deque[float]:
        events = self._events.setdefault(key, deque())
        while events and now - events[0] >= self.window_seconds:
            events.popleft()
        if not events:
            self._events.pop(key, None)
            events = self._events.setdefault(key, deque())
        return events

    def hit(self, key: str) -> bool:
        """사건 1건을 기록한다. 한도를 넘었으면 기록하지 않고 False."""
        now = self.clock()
        events = self._prune(key, now)
        if len(events) >= self.limit:
            return False
        events.append(now)
        return True

    def retry_after(self, key: str) -> int:
        """가장 오래된 사건이 창을 벗어날 때까지 남은 초(올림)."""
        now = self.clock()
        events = self._prune(key, now)
        if not events:
            return 0
        return max(1, int(self.window_seconds - (now - events[0]) + 0.999))


@dataclass
class LoginLockout:
    """아이디+IP 조합 실패 `max_failures`회 → `lock_seconds` 잠금. 성공하면 카운터를 지운다."""

    max_failures: int
    lock_seconds: float
    clock: Callable[[], float] = time.monotonic
    _failures: dict[str, int] = field(default_factory=dict)
    _locked_until: dict[str, float] = field(default_factory=dict)

    def locked_for(self, key: str) -> int:
        """잠겨 있으면 남은 초, 아니면 0. 잠금이 끝나면 카운터도 초기화한다(policies.md > 2.1)."""
        until = self._locked_until.get(key)
        if until is None:
            return 0
        remaining = until - self.clock()
        if remaining <= 0:
            self._locked_until.pop(key, None)
            self._failures.pop(key, None)
            return 0
        return max(1, int(remaining + 0.999))

    def fail(self, key: str) -> None:
        count = self._failures.get(key, 0) + 1
        self._failures[key] = count
        if count >= self.max_failures:
            self._locked_until[key] = self.clock() + self.lock_seconds

    def succeed(self, key: str) -> None:
        self._failures.pop(key, None)
        self._locked_until.pop(key, None)
