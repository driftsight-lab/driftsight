"""창 집계 — 표본 수·점수·환각 비율과 창별 분배."""

from datetime import UTC, datetime, timedelta

from src.drift.repository import TraceSample
from src.drift.stats import split_by_window, window_stats
from src.drift.window import Window

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)


def sample(minutes: float, quality: float, hallucinated: bool = False) -> TraceSample:
    return TraceSample(T0 + timedelta(minutes=minutes), quality, hallucinated)


def test_window_stats_counts_and_rate() -> None:
    stats = window_stats(Window(T0, T0 + W), [sample(0, 0.9), sample(1, 0.2, True), sample(2, 0.7)])
    assert stats["sample_count"] == 3
    assert list(stats["scores"]) == [0.9, 0.2, 0.7]
    assert stats["hallucination_rate"] == 1 / 3
    assert stats["window_start"] == "2026-11-18T09:00:00+00:00"
    assert stats["window_end"] == "2026-11-18T09:05:00+00:00"
    assert "embeddings" not in stats


def test_empty_window() -> None:
    stats = window_stats(Window(T0, T0 + W), [])
    assert stats["sample_count"] == 0
    assert list(stats["scores"]) == []
    assert stats["hallucination_rate"] == 0.0


def test_split_by_window_keeps_window_order_and_half_open_bounds() -> None:
    windows = [Window(T0 + W, T0 + 2 * W), Window(T0, T0 + W)]  # 최근순(baseline 조회 순서)
    got = split_by_window(
        windows,
        [sample(0, 0.1), sample(4.99, 0.2), sample(5, 0.3), sample(11, 0.4)],
    )
    assert [list(s["scores"]) for s in got] == [[0.3], [0.1, 0.2]]


def test_window_stats_with_embeddings_keeps_only_present_vectors() -> None:
    samples = [
        TraceSample(T0, 0.9, False, (1.0, 0.0)),
        TraceSample(T0 + timedelta(minutes=1), 0.8, False),  # 임베딩 없음(아직 생성 전·다른 모델)
        TraceSample(T0 + timedelta(minutes=2), 0.7, False, (0.0, 1.0)),
    ]
    stats = window_stats(Window(T0, T0 + W), samples, with_embeddings=True)
    assert stats["sample_count"] == 3
    assert [tuple(v) for v in stats["embeddings"]] == [(1.0, 0.0), (0.0, 1.0)]


def test_window_stats_with_embeddings_but_none_present_is_empty_list() -> None:
    stats = window_stats(Window(T0, T0 + W), [sample(0, 0.9)], with_embeddings=True)
    assert list(stats["embeddings"]) == []


def test_split_by_window_passes_embeddings_flag() -> None:
    got = split_by_window(
        [Window(T0, T0 + W)], [TraceSample(T0, 0.9, False, (1.0,))], with_embeddings=True
    )
    assert [list(v) for v in got[0]["embeddings"]] == [[1.0]]
