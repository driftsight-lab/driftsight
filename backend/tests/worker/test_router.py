"""Router 경계값·분포 수렴 — test-plan.md > 8.1-1 (TDD)."""

import pytest

from src.interfaces.exceptions import RoutingConfigError
from src.interfaces.protocols import Router
from src.interfaces.types import DetectionResult, RoutingDecision
from src.worker.router import ThresholdSampleRouter


def _results(*scores: float) -> list[DetectionResult]:
    return [
        {"trace_id": f"{i:032x}", "score": s, "spans": [], "latency_ms": 1}
        for i, s in enumerate(scores)
    ]


def _one(score: float, threshold: float, sample_rate: float) -> RoutingDecision:
    return ThresholdSampleRouter().route(_results(score), threshold, sample_rate, rng_seed=1)[0]


def test_satisfies_router_protocol() -> None:
    assert isinstance(ThresholdSampleRouter(), Router)


@pytest.mark.parametrize(
    ("threshold", "sample_rate", "score", "to_stage2", "reason"),
    [
        (0.0, 0.0, 0.5, True, "threshold"),
        (1.0, 0.0, 0.9, False, "none"),
        (0.5, 0.0, 0.5, True, "threshold"),  # 경계 포함
        (0.5, 0.0, 0.4, False, "none"),
        (0.5, 1.0, 0.4, True, "sample"),
        (0.5, 1.0, 0.7, True, "threshold"),  # 임계값 우선
        (1.0, 0.0, 1.0, True, "threshold"),
    ],
)
def test_boundaries(
    threshold: float, sample_rate: float, score: float, to_stage2: bool, reason: str
) -> None:
    decision = _one(score, threshold, sample_rate)

    assert (decision["to_stage2"], decision["reason"]) == (to_stage2, reason)


def test_keeps_length_order_and_trace_ids() -> None:
    results = _results(0.9, 0.1, 0.5)

    decisions = ThresholdSampleRouter().route(results, 0.5, 0.0)

    assert [d["trace_id"] for d in decisions] == [r["trace_id"] for r in results]
    assert [d["reason"] for d in decisions] == ["threshold", "none", "threshold"]


def test_empty_input_returns_empty() -> None:
    assert ThresholdSampleRouter().route([], 0.5, 0.1) == []


def test_sample_rate_converges_with_fixed_seed() -> None:
    n = 10_000
    decisions = ThresholdSampleRouter().route(_results(*([0.1] * n)), 0.5, 0.1, rng_seed=42)

    ratio = sum(d["reason"] == "sample" for d in decisions) / n
    assert ratio == pytest.approx(0.1, abs=0.01)


def test_same_seed_same_selection() -> None:
    results = _results(*([0.2] * 200))
    router = ThresholdSampleRouter()

    first = router.route(results, 0.5, 0.3, rng_seed=7)
    second = router.route(results, 0.5, 0.3, rng_seed=7)

    assert first == second


def test_threshold_hits_are_not_in_sample_population() -> None:
    """τ 이상 건은 표본 추첨 대상이 아니다 — 표본 수가 τ 미만 건에서만 나온다."""
    results = _results(*([0.9] * 500 + [0.1] * 500))

    decisions = ThresholdSampleRouter().route(results, 0.5, 1.0, rng_seed=3)

    assert [d["reason"] for d in decisions[:500]] == ["threshold"] * 500
    assert [d["reason"] for d in decisions[500:]] == ["sample"] * 500


def test_invariants() -> None:
    results = _results(*[i / 100 for i in range(100)])

    decisions = ThresholdSampleRouter().route(results, 0.6, 0.2, rng_seed=5)

    for r, d in zip(results, decisions, strict=True):
        assert d["to_stage2"] == (d["reason"] in ("threshold", "sample"))
        assert (not d["to_stage2"]) == (d["reason"] == "none")
        if r["score"] >= 0.6:
            assert d["reason"] == "threshold"


@pytest.mark.parametrize(("threshold", "sample_rate"), [(-0.1, 0.0), (1.1, 0.0), (0.5, -0.01)])
def test_out_of_range_policy_is_rejected(threshold: float, sample_rate: float) -> None:
    with pytest.raises(RoutingConfigError):
        ThresholdSampleRouter().route(_results(0.5), threshold, sample_rate)


def test_out_of_range_rejected_even_for_empty_input() -> None:
    with pytest.raises(RoutingConfigError):
        ThresholdSampleRouter().route([], 0.5, 1.5)
