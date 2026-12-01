"""재시도 간격 — policies.md > 4 · 6.1 (첫 시도 + 재시도 3회, 2s → 8s → 32s)."""

from datetime import timedelta

import pytest

from src.worker.queue import MAX_RETRIES, retry_delay


@pytest.mark.parametrize(("attempts", "seconds"), [(1, 2), (2, 8), (3, 32)])
def test_backoff_by_attempts(attempts: int, seconds: int) -> None:
    assert retry_delay(attempts) == timedelta(seconds=seconds)


def test_fails_after_three_retries() -> None:
    assert MAX_RETRIES == 3
    assert retry_delay(4) is None


def test_input_error_fails_immediately() -> None:
    assert retry_delay(1, retryable=False) is None
