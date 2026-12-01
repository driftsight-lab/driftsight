"""2단 라우팅 격자 지표 — 누락률·추정 오차·비용 절감률 (test-plan.md > 8.1-4, protocol.md > B-2)."""

import numpy as np
import pytest

from src.worker.routing_grid import (
    GridRow,
    estimate_miss_rate,
    grid_cell,
    miss_rate,
    route,
    run_grid,
)


def test_miss_rate_counts_hallucinated_not_routed() -> None:
    # 전수 채점 기준 환각 100건 중 10건을 2단계로 보내지 않았다 → 0.1 (8.1-4)
    gold = np.array([True] * 100 + [False] * 50)
    routed = np.array([True] * 90 + [False] * 10 + [True] * 50)
    assert miss_rate(gold, routed) == pytest.approx(0.1)


def test_miss_rate_without_hallucination_is_zero() -> None:
    assert miss_rate(np.array([False, False]), np.array([False, True])) == 0.0


def test_route_threshold_first_and_sample_excludes_threshold() -> None:
    scores = np.array([0.9, 0.8, 0.1, 0.2, 0.3])
    by_threshold, by_sample = route(scores, tau=0.5, r=1.0, rng=np.random.default_rng(0))
    assert by_threshold.tolist() == [True, True, False, False, False]
    assert by_sample.tolist() == [False, False, True, True, True]  # 임계값 선택 건은 표본에서 제외


def test_estimate_is_none_without_sample() -> None:
    gold = np.array([True, False])
    no_sample = np.array([False, False])
    assert estimate_miss_rate(gold, by_sample=no_sample, routed=no_sample) is None


def test_estimate_converges_to_true_miss_rate() -> None:
    """r=0.1 표본 추정의 95% 신뢰구간이 실제 누락률을 덮는 비율이 95% 근처 (n=10,000)."""
    rng = np.random.default_rng(7)
    n = 10_000
    gold = rng.random(n) < 0.2
    # 1단계가 환각을 70% 확률로 높은 점수로 본다 → 나머지 30%가 누락 후보
    scores = np.where(gold & (rng.random(n) < 0.7), 0.9, rng.random(n) * 0.5)
    covered, errors = 0, []
    seeds = range(200)
    for seed in seeds:
        by_threshold, by_sample = route(scores, 0.5, 0.1, np.random.default_rng(seed))
        routed = by_threshold | by_sample
        truth = miss_rate(gold, routed)
        est = estimate_miss_rate(gold, by_sample=by_sample, routed=routed)
        assert est is not None
        errors.append(est.value - truth)
        covered += est.ci_low <= truth <= est.ci_high
    assert abs(float(np.mean(errors))) < 0.01
    assert covered / len(seeds) >= 0.9


def test_grid_cell_cost_saving_by_calls_and_by_cost() -> None:
    rows = [
        GridRow("a", 0.9, True, 0.004),
        GridRow("b", 0.2, False, 0.001),
        GridRow("c", 0.1, False, 0.001),
        GridRow("d", 0.7, True, 0.002),
    ]
    cell = grid_cell(rows, tau=0.5, r=0.0, seed=42)
    assert cell["stage2_rate"] == pytest.approx(0.5)
    assert cell["cost_saving_calls"] == pytest.approx(0.5)
    # 2단 구조 비용 = 보낸 응답(a·d)의 실제 2단계 비용 → 1 − 0.006 / 0.008
    assert cell["cost_saving_usd"] == pytest.approx(0.25)
    assert cell["miss_rate"] == 0.0
    assert cell["miss_rate_est"] is None


def test_run_grid_reports_every_cell_with_seed_summary() -> None:
    rows = [GridRow(str(i), i / 100, i % 3 == 0, 0.001) for i in range(100)]
    report = run_grid(rows, taus=[0.3, 0.7], rs=[0.0, 0.1], seeds=[42, 43, 44])
    assert report["n"] == 100
    assert len(report["grid"]) == 4
    cell = next(c for c in report["grid"] if c["tau"] == 0.7 and c["r"] == 0.1)
    assert cell["seeds"] == [42, 43, 44]
    assert set(cell["miss_rate"]) == {"mean", "std"}
