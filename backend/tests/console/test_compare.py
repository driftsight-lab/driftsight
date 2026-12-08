"""버전 비교 통계 — api.md 4.4 비고 (히스토그램·표준편차·최소 표본·검정)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.console.errors import ApiError
from src.console.versions.compare import (
    MIN_SAMPLES,
    Sample,
    compare_window,
    side_body,
    significance,
)


def test_side_body_stats_and_histogram() -> None:
    s = Sample(
        [0.0, 0.05, 0.5, 1.0],
        hallucinated=1,
        costs=[0.01, 0.03, 0.02, 0.02],
        latencies=[100, 200, 300, 400],
    )

    body = side_body("v1", s)

    assert body["sampleCount"] == 4
    assert body["meanScore"] == pytest.approx(0.3875)
    assert body["stdScore"] == pytest.approx(0.4661, abs=1e-4)  # 표본 표준편차(ddof=1)
    assert body["scoreHistogram"] == [2, 0, 0, 0, 0, 1, 0, 0, 0, 1]  # 1.0은 마지막 칸
    assert body["hallucinationRate"] == 0.25
    assert body["avgCostUsd"] == 0.02
    assert body["p95LatencyMs"] == 385.0


def test_histogram_edges_go_to_their_own_bin() -> None:
    # 품질 점수는 NUMERIC(5,4)에서 변환되므로 0.3 같은 경계값이 그대로 들어온다 (#149)
    scores = [float(Decimal(f"0.{i}000")) for i in range(1, 10)]
    s = Sample(scores, hallucinated=0, costs=[0.0] * 9, latencies=[1] * 9)

    assert side_body("v", s)["scoreHistogram"] == [0, 1, 1, 1, 1, 1, 1, 1, 1, 1]


def test_side_body_empty() -> None:
    body = side_body("v", Sample([], 0, [], []))

    assert body["sampleCount"] == 0
    assert body["meanScore"] is None and body["stdScore"] is None
    assert body["scoreHistogram"] == [0] * 10


def test_significance_requires_minimum_samples() -> None:
    result = significance([0.5] * (MIN_SAMPLES - 1), [0.5] * 100)

    assert result["pValue"] is None and result["isSignificant"] is False
    assert "표본 부족" in result["note"]


def test_significance_detects_shift() -> None:
    a = [0.9 - i * 0.001 for i in range(40)]
    b = [0.3 + i * 0.001 for i in range(40)]

    shifted = significance(a, b)
    same = significance(a, list(a))

    assert shifted["testName"] == "mann_whitney_u"
    assert shifted["isSignificant"] is True and shifted["pValue"] < 0.05
    assert same["isSignificant"] is False


def test_compare_window_requires_both_bounds() -> None:
    assert compare_window(None, None) is None
    with pytest.raises(ApiError):
        compare_window(datetime(2026, 12, 1, tzinfo=UTC), None)
