"""창 배분 기준 — test-plan.md > 8.1-3 · policies.md > 3.4 판정 시점."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from src.drift.window import Window, due_windows, window_of

W = 300  # 5분


def t(hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(2026, 11, 18, hh, mm, ss, tzinfo=UTC)


class TestWindowOf:
    def test_async_delay_uses_started_at(self) -> None:
        # started_at=09:04 (평가는 09:06에 끝나도) → 09:00~09:05 창
        assert window_of(t(9, 4), W) == Window(t(9, 0), t(9, 5))

    def test_window_start_is_included(self) -> None:
        assert window_of(t(9, 0), W) == Window(t(9, 0), t(9, 5))

    def test_window_end_goes_to_next_window(self) -> None:
        assert window_of(t(9, 5), W) == Window(t(9, 5), t(9, 10))

    def test_just_before_end(self) -> None:
        ts = t(9, 5) - timedelta(microseconds=1)
        assert window_of(ts, W) == Window(t(9, 0), t(9, 5))

    def test_other_timezone_is_normalized_to_utc(self) -> None:
        kst = timezone(timedelta(hours=9))
        ts = datetime(2026, 11, 18, 18, 4, tzinfo=kst)  # 09:04 UTC
        win = window_of(ts, W)
        assert win == Window(t(9, 0), t(9, 5))
        assert win.start.tzinfo == UTC

    def test_fifteen_minute_window(self) -> None:
        assert window_of(t(9, 29), 900) == Window(t(9, 15), t(9, 30))

    def test_naive_datetime_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            window_of(datetime(2026, 11, 18, 9, 4), W)

    def test_non_positive_size_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            window_of(t(9, 4), 0)

    def test_contains_is_half_open(self) -> None:
        win = Window(t(9, 0), t(9, 5))
        assert win.contains(t(9, 0))
        assert win.contains(t(9, 4, 59))
        assert not win.contains(t(9, 5))
        assert win.size_sec == W


class TestDueWindows:
    def test_waits_for_settle_delay(self) -> None:
        # 09:05에 닫힌 창은 정착 지연 30초가 지나야 판정한다
        assert due_windows(t(9, 5, 29), W, 30, last_recorded_start=t(8, 55), max_windows=12) == []
        assert due_windows(t(9, 5, 30), W, 30, last_recorded_start=t(8, 55), max_windows=12) == [
            Window(t(9, 0), t(9, 5))
        ]

    def test_recorded_window_is_not_judged_again(self) -> None:
        assert due_windows(t(9, 6), W, 30, last_recorded_start=t(9, 0), max_windows=12) == []

    def test_fills_gap_after_last_recorded(self) -> None:
        got = due_windows(t(9, 16), W, 30, last_recorded_start=t(8, 55), max_windows=12)
        assert got == [
            Window(t(9, 0), t(9, 5)),
            Window(t(9, 5), t(9, 10)),
            Window(t(9, 10), t(9, 15)),
        ]

    def test_catch_up_is_capped(self) -> None:
        got = due_windows(t(12, 1), W, 30, last_recorded_start=t(8, 0), max_windows=12)
        assert len(got) == 12
        assert got[-1] == Window(t(11, 55), t(12, 0))
        assert got[0] == Window(t(11, 0), t(11, 5))

    def test_first_run_takes_recent_windows(self) -> None:
        got = due_windows(t(9, 11), W, 30, last_recorded_start=None, max_windows=2)
        assert got == [Window(t(9, 0), t(9, 5)), Window(t(9, 5), t(9, 10))]

    def test_ordered_oldest_first(self) -> None:
        got = due_windows(t(9, 21), W, 0, last_recorded_start=t(9, 0), max_windows=12)
        assert [w.start for w in got] == sorted(w.start for w in got)
