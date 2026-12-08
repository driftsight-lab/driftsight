"""라우팅 정책 시뮬레이션 계산식 — api.md > 6.2 계산식."""

from decimal import Decimal

import pytest

from src.console.errors import ApiError
from src.console.routing.repository import SimRow
from src.console.routing.router import _axis
from src.console.routing.service import snapshot
from src.console.routing.simulation import simulate, simulate_cell


def _row(score: float, label: bool | None, *, sample: bool = False, cost: str | None = None):
    judged = cost is not None
    return SimRow(score, judged, label, sample, Decimal(cost) if cost else None)


# N=6: 점수 ≥ 0.5 두 건(임계값으로 채점), 그 아래 네 건 중 두 건만 표본으로 채점
ROWS = [
    _row(0.9, True, cost="0.01"),
    _row(0.8, False, cost="0.02"),
    _row(0.2, True, sample=True, cost="0.03"),
    _row(0.1, False, sample=True, cost="0.04"),
    _row(0.05, None),
    _row(0.3, None),
]
MEAN_COST = 0.025


def test_cell_counts_cost_and_miss() -> None:
    cell = simulate_cell(ROWS, 0.5, 0.1, MEAN_COST)
    # T=2, N−T=4 → 2 + 0.1×4 = 2.4건, 절감 1 − 2.4/6
    assert cell["stage2Count"] == 2.4
    assert cell["savingRate"] == 0.6
    assert cell["estimatedCostUsd"] == pytest.approx(0.06)
    # p̂_low = 1/2 → Ĥ_low = 2, p̂_high = 1/2 → Ĥ_high = 1, 누락 = 0.9 × 2 / 3
    assert cell["missRate"] == 0.6


def test_r_zero_misses_all_low_hallucinations() -> None:
    assert simulate_cell(ROWS, 0.5, 0.0, MEAN_COST)["missRate"] == pytest.approx(0.6667)


def test_miss_is_null_without_sample_results_below_tau() -> None:
    rows = [_row(0.9, True, cost="0.01"), _row(0.1, None)]
    assert simulate_cell(rows, 0.5, 0.05, 0.01)["missRate"] is None


def test_unverifiable_is_left_out_of_rates() -> None:
    rows = [*ROWS, SimRow(0.15, True, None, True, Decimal("0.05"))]
    # 표본으로 채점됐지만 UNVERIFIABLE(None)인 건은 p̂_low에 들어가지 않는다
    assert simulate_cell(rows, 0.5, 0.1, MEAN_COST)["missRate"] == pytest.approx(
        0.9 * 2.5 / 3.5, abs=1e-4
    )


def test_grid_and_baseline() -> None:
    report = simulate(ROWS, [0.3, 0.5], [0.0, 0.1])
    assert len(report["grid"]) == 4
    assert report["traceCount"] == 6
    assert report["baseline"]["fullJudgeCostUsd"] == pytest.approx(6 * MEAN_COST)
    assert report["note"]


def test_empty_window_and_no_stage2() -> None:
    empty = simulate([], [0.5], [0.1])
    assert empty["grid"] == [] and empty["traceCount"] == 0
    report = simulate([_row(0.9, None), _row(0.1, None)], [0.5], [0.1])
    assert report["baseline"]["fullJudgeCostUsd"] is None
    assert report["grid"][0]["estimatedCostUsd"] is None


def test_trace_count_when_saving_rate_is_one() -> None:
    # τ보다 높은 점수가 없고 r=0이면 stage2Count=0, savingRate=1 — 역산으로는 N을 알 수 없다
    report = simulate(ROWS, [0.95], [0.0])
    assert report["grid"][0]["savingRate"] == 1.0
    assert report["traceCount"] == len(ROWS)


def test_axis_parsing() -> None:
    assert _axis("0.3, 0.5,0.7") == [0.3, 0.5, 0.7]
    for bad in ("", "a", "1.2", ",".join(["0.1"] * 11), "nan"):
        with pytest.raises(ApiError):
            _axis(bad)


def test_snapshot_hash_is_stable_per_content() -> None:
    assert snapshot(0.5, 0.05).content_hash == snapshot(0.5, 0.05).content_hash
    assert snapshot(0.5, 0.05).content_hash != snapshot(0.5, 0.1).content_hash
    assert snapshot(0.5, 0.05).config == {"threshold": 0.5, "sample_rate": 0.05}
