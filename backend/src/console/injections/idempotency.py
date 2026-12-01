"""`Idempotency-Key` 응답 캐시 (api.md > 0.3 · 9.2) — 60초, 사용자별, 프로세스 메모리.

서버가 1대라 메모리로 충분하다(policies.md > 1.1 로그인 잠금과 같은 판단).
"""

import time
from collections.abc import Callable
from typing import Any

IDEMPOTENCY_TTL_SECONDS = 60


class IdempotencyCache:
    def __init__(
        self, ttl: float = IDEMPOTENCY_TTL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._items: dict[tuple[str, str], tuple[float, int, dict[str, Any]]] = {}

    def _prune(self, now: float) -> None:
        for key in [k for k, (exp, _, _) in self._items.items() if exp <= now]:
            del self._items[key]

    def get(self, user: str, key: str) -> tuple[int, dict[str, Any]] | None:
        now = self._clock()
        self._prune(now)
        hit = self._items.get((user, key))
        return None if hit is None else (hit[1], hit[2])

    def put(self, user: str, key: str, status: int, body: dict[str, Any]) -> None:
        self._items[(user, key)] = (self._clock() + self._ttl, status, body)
