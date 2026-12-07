"""고정 임계값 판정기 — backend `tests/drift/test_fixed_threshold.py`와 같은 입력·기대값(일치 테스트).

backend의 등록(REGISTRY·설정) 테스트는 Drift Monitor 쪽 책임이라 옮기지 않는다.
"""

import pytest

from src.drift.fixed_threshold import FixedThresholdDetector
from src.drift.types import DriftConfigError, WindowStats
from tests.drift_contract import check_drift_detector


def win(scores: list[float], rate: float = 0.0, count: int | None = None) -> WindowStats:
    return {
        "window_start": "2026-12-01T00:00:00Z",
        "window_end": "2026-12-01T00:05:00Z",
        "sample_count": len(scores) if count is None else count,
        "scores": scores,
        "hallucination_rate": rate,
    }


BASE = [win([0.9] * 40, rate=0.1) for _ in range(12)]


@pytest.mark.parametrize("metric", ["quality_score", "hallucination_rate"])
def test_meets_contract(metric: str) -> None:
    check_drift_detector(FixedThresholdDetector(metric))


def test_quality_drop_above_threshold_is_drift() -> None:
    verdict = FixedThresholdDetector(threshold=0.3).judge(win([0.5] * 30), BASE)
    assert verdict["is_drift"] and not verdict["deferred"]
    assert verdict["drift_score"] == pytest.approx(0.4)


def test_quality_drop_equal_to_threshold_is_not_drift() -> None:
    verdict = FixedThresholdDetector(threshold=0.25).judge(win([0.65] * 30), BASE)
    assert verdict["drift_score"] == pytest.approx(0.25)
    assert not verdict["is_drift"]


def test_quality_improvement_is_negative_score() -> None:
    base = [win([0.6] * 40) for _ in range(12)]
    verdict = FixedThresholdDetector().judge(win([0.9] * 30), base)
    assert verdict["drift_score"] == pytest.approx(-0.3) and not verdict["is_drift"]


def test_baseline_is_pooled_over_samples() -> None:
    # 창 평균의 평균(0.5)이 아니라 표본 전체 평균((0.9*90 + 0.1*10) / 100 = 0.82)
    base = [win([0.9] * 90)] + [win([0.1] * 10)] + [win([0.9] * 40) for _ in range(10)]
    verdict = FixedThresholdDetector(threshold=0.0).judge(win([0.8] * 30), base)
    expected = (0.9 * 490 + 0.1 * 10) / 500 - 0.8
    assert verdict["drift_score"] == pytest.approx(expected)


def test_hallucination_rate_rise() -> None:
    det = FixedThresholdDetector("hallucination_rate", threshold=0.3)
    verdict = det.judge(win([0.5] * 30, rate=0.5), BASE)
    assert verdict["drift_score"] == pytest.approx(0.4) and verdict["is_drift"]
    assert not det.judge(win([0.5] * 30, rate=0.3), BASE)["is_drift"]


def test_config_overrides_threshold() -> None:
    det = FixedThresholdDetector(threshold=0.3)
    assert det.judge(win([0.7] * 30), BASE, {"threshold": 0.1})["is_drift"]


@pytest.mark.parametrize(
    ("current", "baseline"),
    [(win([0.1] * 29), BASE), (win([0.1] * 30), BASE[:11])],
)
def test_defers_on_small_sample_or_short_baseline(
    current: WindowStats, baseline: list[WindowStats]
) -> None:
    verdict = FixedThresholdDetector().judge(current, baseline)
    assert verdict == {**verdict, "is_drift": False, "drift_score": None, "deferred": True}


def test_defers_when_baseline_has_no_scores() -> None:
    empty = [win([], count=0) for _ in range(12)]
    assert FixedThresholdDetector().judge(win([0.1] * 30), empty)["deferred"]
    det = FixedThresholdDetector("hallucination_rate")
    assert det.judge(win([0.1] * 30, rate=0.9), empty)["deferred"]


def test_rejects_unsupported_metric_and_bad_threshold() -> None:
    with pytest.raises(DriftConfigError):
        FixedThresholdDetector("embedding_distance")
    with pytest.raises(DriftConfigError):
        FixedThresholdDetector(threshold=1.5)
    with pytest.raises(DriftConfigError):
        FixedThresholdDetector().judge(win([0.1] * 30), BASE, {"threshold": -0.1})


# --- model 쪽 추가: baseline 최소 창 수 인자 (policies.md > 3.4 비례 조정) ---


def test_min_baseline_is_configurable() -> None:
    det = FixedThresholdDetector(threshold=0.3, min_baseline=4)
    assert det.judge(win([0.5] * 30), BASE[:4])["is_drift"]
    assert det.judge(win([0.5] * 30), BASE[:3])["deferred"]


def test_rejects_min_baseline_below_one() -> None:
    with pytest.raises(DriftConfigError):
        FixedThresholdDetector(min_baseline=0)
