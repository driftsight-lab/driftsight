"""KS 검정 판정기 — 계약 테스트(interfaces.md > 9.2)와 판정 규칙(ADR-029)."""

import copy
import math
import random

import pytest

from src.drift.detectors import REGISTRY, build_bindings
from src.drift.ks_test import DEFAULT_ALPHA, KsTestDetector
from src.drift.settings import DriftSettings
from src.interfaces.exceptions import DriftConfigError
from src.interfaces.types import WindowStats
from tests.drift.timing import median_seconds
from tests.interfaces.contract import check_drift_detector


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
    # 단측: 점수가 올라간 쪽은 저하가 아니다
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
    # 창 1개만 낮아도 합친 표본 1개로 비교한다(창별 비교가 아니다)
    base = [win(spread(0.5, 150))] + [win(spread(0.85, 150)) for _ in range(11)]
    verdict = KsTestDetector().judge(win(spread(0.85, 150)), base)
    pooled = sorted(s for w in base for s in w["scores"])
    current = sorted(spread(0.85, 150))

    def cdf(xs: list[float], x: float) -> float:
        return sum(1 for v in xs if v <= x) / len(xs)

    expected = max(cdf(current, x) - cdf(pooled, x) for x in pooled + current)
    assert verdict["drift_score"] == pytest.approx(max(0.0, expected))


def test_alpha_decides_boundary() -> None:
    # 조금만 낮아진 창: p가 0.01과 0.5 사이가 되도록 고른 값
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
    assert median_seconds(lambda: det.judge(current, base)) < 0.1


def test_registered_with_default_alpha() -> None:
    settings = DriftSettings(
        database_url="postgresql+asyncpg://u:p@h/db",
        drift_detectors="fixed_threshold:quality_score,ks_test:quality_score",
    )  # type: ignore[arg-type]
    bindings = build_bindings(settings)
    assert "ks_test" in REGISTRY
    ks = bindings[1]
    assert ks.pair == ("ks_test", "quality_score")
    assert ks.config == {"alpha": DEFAULT_ALPHA} == {"alpha": 0.01}


def test_registered_with_alpha_from_settings() -> None:
    settings = DriftSettings(
        database_url="postgresql+asyncpg://u:p@h/db",
        drift_detectors="fixed_threshold:quality_score,ks_test:quality_score",
        drift_ks_alpha=0.05,
    )  # type: ignore[arg-type]
    ks = build_bindings(settings)[1]
    assert ks.config == {"alpha": 0.05}
    # 같은 창이라도 설정한 α로 판정한다 — 기록된 설정과 실제 판정 기준이 같아야 한다
    current = win(spread(0.85, 150))
    assert ks.detector.judge(current, BASE) == KsTestDetector(alpha=0.05).judge(current, BASE)


def test_registry_rejects_unsupported_metric() -> None:
    settings = DriftSettings(
        database_url="postgresql+asyncpg://u:p@h/db",
        drift_detectors="ks_test:hallucination_rate",
        drift_incident_detector="ks_test:hallucination_rate",
    )  # type: ignore[arg-type]
    with pytest.raises(DriftConfigError):
        build_bindings(settings)
