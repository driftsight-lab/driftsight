"""메모리 요청 한도 — 조회 300회/분, 로그인 5회 실패 10분 잠금(api.md > 0.8)."""

from src.console.ratelimit import LoginLockout, SlidingWindowLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_sliding_window_blocks_after_limit_and_recovers() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=3, window_seconds=60, clock=clock)

    assert [limiter.hit("u") for _ in range(4)] == [True, True, True, False]
    assert limiter.retry_after("u") == 60
    assert limiter.hit("other") is True

    clock.now = 59.5
    assert limiter.hit("u") is False
    clock.now = 60.0
    assert limiter.hit("u") is True


def test_lockout_after_five_failures_for_ten_minutes() -> None:
    clock = FakeClock()
    lock = LoginLockout(max_failures=5, lock_seconds=600, clock=clock)

    for _ in range(4):
        lock.fail("admin|1.2.3.4")
    assert lock.locked_for("admin|1.2.3.4") == 0
    lock.fail("admin|1.2.3.4")
    assert lock.locked_for("admin|1.2.3.4") == 600
    assert lock.locked_for("admin|5.6.7.8") == 0

    clock.now = 600
    assert lock.locked_for("admin|1.2.3.4") == 0
    lock.fail("admin|1.2.3.4")  # 잠금이 풀리면 카운터도 초기화된다
    assert lock.locked_for("admin|1.2.3.4") == 0


def test_success_clears_failures() -> None:
    lock = LoginLockout(max_failures=2, lock_seconds=600, clock=FakeClock())
    lock.fail("k")
    lock.succeed("k")
    lock.fail("k")
    assert lock.locked_for("k") == 0
