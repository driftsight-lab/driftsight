"""판정기 판정 시간 측정 — 1회 측정은 CI 부하에 흔들리므로 여러 번 잰 중앙값을 쓴다."""

import statistics
import time
from collections.abc import Callable

RUNS = 7


def median_seconds(fn: Callable[[], object], runs: int = RUNS) -> float:
    """`fn`을 한 번 예열한 뒤 `runs`번 실행해 실행 시간(초) 중앙값을 돌려준다."""
    fn()  # 예열
    samples = []
    for _ in range(runs):
        started = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - started)
    return statistics.median(samples)
