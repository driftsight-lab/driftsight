"""점수 방향 변환·대시보드 응답 조립 — erd.md 1장, api.md 2.2~2.4 비고."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.console.errors import ApiError
from src.console.metrics.repository import ChangeRow, CostTotals, SummaryRow, WindowRow
from src.console.metrics.service import change_label, point_body, projection, summary_body
from src.console.params import make_range
from src.console.scoring import final_label, is_hallucinated, quality_score, ratio


@pytest.mark.parametrize(
    ("stage1", "stage2", "expected"),
    [
        (Decimal("0.9"), None, pytest.approx(0.1)),
        (Decimal("0.9"), Decimal("0.7"), 0.7),  # stage 2가 있으면 그 값
        (None, None, None),
        (Decimal("0"), None, 1.0),
        (Decimal("1"), Decimal("0"), 0.0),
    ],
)
def test_quality_score_direction(
    stage1: Decimal | None, stage2: Decimal | None, expected: object
) -> None:
    assert quality_score(stage1, stage2) == expected


def test_final_label_prefers_stage2() -> None:
    assert final_label("HALLUCINATED", "SUPPORTED") == "SUPPORTED"
    assert final_label("HALLUCINATED", None) == "HALLUCINATED"
    assert is_hallucinated("SUPPORTED", "HALLUCINATED")
    assert not is_hallucinated(None, None)


def test_ratio_none_when_empty() -> None:
    assert ratio(0, 0) is None
    assert ratio(1, 4) == 0.25


def test_summary_empty_is_null_not_zero() -> None:
    body = summary_body(SummaryRow(0, 0, 0, 0, None, Decimal(0), Decimal(0), None))

    assert body["avgQualityScore"] is None
    assert body["hallucinationRate"] is None
    assert body["p95LatencyMs"] == 0
    assert body["stage2Ratio"] == 0.0
    assert body["totalCostUsd"] == 0.0


def test_summary_totals() -> None:
    body = summary_body(
        SummaryRow(4, 3, 1, 1, Decimal("0.55"), Decimal("0.004"), Decimal("0.02"), 180.0)
    )

    assert body["totalCostUsd"] == 0.024
    assert body["hallucinationRate"] == pytest.approx(0.3333)
    assert body["stage2Ratio"] == pytest.approx(0.3333)


def _window(drift: Decimal | None) -> WindowRow:
    start = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    return WindowRow(start, 12, Decimal("0.81"), Decimal("0.2"), drift, False)


def test_point_deferred_when_drift_score_null() -> None:
    assert point_body(_window(None), "quality_score")["deferred"] is True
    point = point_body(_window(Decimal("0.05")), "embedding_distance")
    assert point["deferred"] is False
    assert point["value"] == 0.05
    assert point["windowStart"] == "2026-12-01T09:00:00Z"
    assert point_body(_window(None), "hallucination_rate")["value"] == 0.2


def test_change_label() -> None:
    at = datetime(2026, 12, 1, tzinfo=UTC)
    assert change_label(ChangeRow(1, "prompt", "deploy", at, "rag-qa-v1", "rag-qa-v2")) == (
        "prompt: rag-qa-v1 → rag-qa-v2"
    )
    assert change_label(ChangeRow(2, "model", "deploy", at, None, "haiku")) == "model: haiku"


def test_projection() -> None:
    # 2단계 2건 0.02 → 1건 0.01, 1단계 10건 → 추정 0.10, 실제 0.02 → 절감 0.8
    assert projection(CostTotals(10, 2, Decimal("0.02"), Decimal("0.02"))) == (0.1, 0.8)
    assert projection(CostTotals(10, 0, Decimal(0), Decimal(0))) == (None, None)


def test_time_range_rules() -> None:
    a = datetime(2026, 12, 1, tzinfo=UTC)
    assert make_range(a, a).start == a
    with pytest.raises(ApiError):
        make_range(a, datetime(2026, 11, 30, tzinfo=UTC))
    with pytest.raises(ApiError):
        make_range(datetime(2026, 8, 1, tzinfo=UTC), a)  # 90일 초과
    naive = make_range(datetime(2026, 12, 1), datetime(2026, 12, 2))
    assert naive.start.tzinfo is UTC
