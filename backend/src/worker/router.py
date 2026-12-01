"""2단 검사 라우터 — interfaces.md > 5.3 Router, policies.md > 3.2."""

from collections.abc import Sequence

from src.interfaces.types import DetectionResult, RoutingDecision


class ThresholdSampleRouter:
    """score >= τ → threshold, 나머지 중 비율 r → sample, 그 외 none."""

    def route(
        self,
        results: Sequence[DetectionResult],
        threshold: float,
        sample_rate: float,
        rng_seed: int | None = None,
    ) -> list[RoutingDecision]:
        raise NotImplementedError
