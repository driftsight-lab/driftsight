"""라우팅 정책 해석·판정 단계 — policies.md > 3.2 (τ·r의 원본), telemetry.md > 5."""

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from src.interfaces.exceptions import RoutingConfigError
from src.interfaces.types import DetectionResult
from src.worker.metrics import WorkerMetrics
from src.worker.router import ThresholdSampleRouter
from src.worker.routing import RoutingPolicy, RoutingStep, policy_from_config


def _results(*scores: float) -> list[DetectionResult]:
    return [
        {"trace_id": f"{i:032x}", "score": s, "spans": [], "latency_ms": 1}
        for i, s in enumerate(scores)
    ]


def test_policy_from_version_config() -> None:
    assert policy_from_config({"threshold": 0.55, "sample_rate": 0.1}, 9) == RoutingPolicy(
        0.55, 0.1, 9
    )


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"threshold": 0.5},
        {"threshold": "x", "sample_rate": 0.1},
        {"threshold": 2, "sample_rate": 0},
    ],
)
def test_broken_version_config_is_rejected(config: dict[str, object]) -> None:
    with pytest.raises(RoutingConfigError):
        policy_from_config(config, 1)


def test_policy_validates_range() -> None:
    with pytest.raises(RoutingConfigError):
        RoutingPolicy(0.5, 1.5)


def test_decide_counts_reasons() -> None:
    reader = InMemoryMetricReader()
    meter = MeterProvider(metric_readers=[reader]).get_meter("test")
    metrics = WorkerMetrics.create(meter)
    step = RoutingStep(ThresholdSampleRouter(), RoutingPolicy(0.5, 0.0), metrics)

    decisions = step.decide(_results(0.9, 0.7, 0.1), RoutingPolicy(0.5, 0.0))

    assert [d["reason"] for d in decisions] == ["threshold", "threshold", "none"]
    data = reader.get_metrics_data()
    assert data is not None
    points = {
        p.attributes["reason"]: p.value
        for rm in data.resource_metrics
        for sm in rm.scope_metrics
        for m in sm.metrics
        if m.name == "app.eval.routed.count"
        for p in m.data.data_points
    }
    assert points == {"threshold": 2, "none": 1}
