"""KS 검정 판정기 — PR #138 backend `tests/drift/test_ks_test.py`와 같은 입력·기대값(일치 테스트).

backend의 등록(REGISTRY·설정) 테스트는 Drift Monitor 쪽 책임이라 옮기지 않는다.
"""

import copy
import math
import random
import time

import pytest

from src.drift.ks_test import KsTestDetector
from src.drift.types import DriftConfigError, WindowStats
from tests.drift_contract import check_drift_detector


def win(scores: list[float], count: int | None = None) -> WindowStats:
    return {
        "window_start": "2026-12-01T00:00:00Z",
        "window_end": "2026-12-01T00:05:00Z",
        "sample_count": len(scores) if count is None else count,
        "scores": scores,
        "hallucination_rate": 0.0,
    }


def spread(center: float, n: int, width: float = 0.1) -> list[float]:
    """`center` 주변에 고르게 퍼진 점수 n개(재현 가능, 0~1 범위)."""
    return [min(1.0, max(0.0, center - width / 2 + width * i / (n - 1))) for i in range(n)]


BASE = [win(spread(0.85, 150)) for _ in range(12)]


def test_meets_contract() -> None:
    check_drift_detector(KsTestDetector())


def test_quality_drop_is_drift() -> None:
    verdict = KsTestDetector().judge(win(spread(0.6, 150)), BASE)
    assert verdict["is_drift"] and not verdict["deferred"]
    assert verdict["drift_score"] == pytest.approx(1.0)  # 두 분포가 겹치지 않으면 D⁺ = 1


def test_quality_improvement_is_not_drift() -> None:
    verdict = KsTestDetector().judge(win(spread(0.98, 150, width=0.04)), BASE)
    assert not verdict["is_drift"] and not verdict["deferred"]
    assert verdict["drift_score"] == pytest.approx(0.0)


def test_same_distribution_is_not_drift() -> None:
    verdict = KsTestDetector().judge(win(spread(0.85, 150)), BASE)
    assert not verdict["is_drift"]
    assert verdict["drift_score"] is not None and 0.0 <= verdict["drift_score"] < 0.05


def test_identical_constant_scores_are_not_drift() -> None:
    base = [win([0.9] * 100) for _ in range(12)]
    verdict = KsTestDetector().judge(win([0.9] * 100), base)
    assert verdict == {**verdict, "is_drift": False, "drift_score": 0.0, "deferred": False}


def test_baseline_is_pooled_over_windows() -> None:
    base = [win(spread(0.5, 150))] + [win(spread(0.85, 150)) for _ in range(11)]
    verdict = KsTestDetector().judge(win(spread(0.85, 150)), base)
    pooled = sorted(s for w in base for s in w["scores"])
    current = sorted(spread(0.85, 150))

    def cdf(xs: list[float], x: float) -> float:
        return sum(1 for v in xs if v <= x) / len(xs)

    expected = max(cdf(current, x) - cdf(pooled, x) for x in pooled + current)
    assert verdict["drift_score"] == pytest.approx(max(0.0, expected))


def test_alpha_decides_boundary() -> None:
    current = win(spread(0.84, 150))
    loose = KsTestDetector().judge(current, BASE, {"alpha": 0.5})
    strict = KsTestDetector().judge(current, BASE, {"alpha": 0.01})
    assert loose["drift_score"] == strict["drift_score"]
    assert loose["is_drift"] and not strict["is_drift"]


def test_config_overrides_constructor_alpha() -> None:
    det = KsTestDetector(alpha=0.5)
    assert det.judge(win(spread(0.84, 150)), BASE)["is_drift"]
    assert not det.judge(win(spread(0.84, 150)), BASE, {"alpha": 0.01})["is_drift"]


@pytest.mark.parametrize(
    ("current", "baseline"),
    [(win(spread(0.1, 29)), BASE), (win(spread(0.1, 30)), BASE[:11])],
)
def test_defers_on_small_sample_or_short_baseline(
    current: WindowStats, baseline: list[WindowStats]
) -> None:
    verdict = KsTestDetector().judge(current, baseline)
    assert verdict == {**verdict, "is_drift": False, "drift_score": None, "deferred": True}


def test_defers_when_scores_missing() -> None:
    empty = [win([], count=0) for _ in range(12)]
    assert KsTestDetector().judge(win(spread(0.1, 30)), empty)["deferred"]
    assert KsTestDetector().judge(win([], count=30), BASE)["deferred"]


@pytest.mark.parametrize("alpha", [0.0, 1.0, -0.1, 1.5, math.nan])
def test_rejects_alpha_out_of_range(alpha: float) -> None:
    with pytest.raises(DriftConfigError):
        KsTestDetector(alpha=alpha)
    with pytest.raises(DriftConfigError):
        KsTestDetector().judge(win(spread(0.6, 150)), BASE, {"alpha": alpha})


@pytest.mark.parametrize("metric", ["hallucination_rate", "embedding_distance"])
def test_rejects_unsupported_metric(metric: str) -> None:
    with pytest.raises(DriftConfigError):
        KsTestDetector(metric)


def test_does_not_mutate_inputs() -> None:
    current, baseline = win(spread(0.6, 150)), copy.deepcopy(BASE)
    before = copy.deepcopy((current, baseline))
    KsTestDetector().judge(current, baseline, {"alpha": 0.05})
    assert (current, baseline) == before


def test_judge_within_100ms() -> None:
    # interfaces.md > 7.3 — 창 1개 기준 100ms. 0.5 rps × 5분 ≈ 150건, baseline 12창
    rng = random.Random(0)
    base = [win([rng.betavariate(8, 2) for _ in range(150)]) for _ in range(12)]
    current = win([rng.betavariate(6, 3) for _ in range(150)])
    det = KsTestDetector()
    det.judge(current, base)  # 예열
    started = time.perf_counter()
    det.judge(current, base)
    assert time.perf_counter() - started < 0.1


# --- model 쪽 추가: baseline 최소 창 수 인자 ---


def test_min_baseline_is_configurable() -> None:
    det = KsTestDetector(min_baseline=4)
    assert det.judge(win(spread(0.6, 150)), BASE[:4])["is_drift"]
    assert det.judge(win(spread(0.6, 150)), BASE[:3])["deferred"]
    with pytest.raises(DriftConfigError):
        KsTestDetector(min_baseline=0)
