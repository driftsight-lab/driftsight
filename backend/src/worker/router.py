"""2단 검사 라우터 — interfaces.md > 5.3 Router, policies.md > 3.2.

- 임계값 판정이 표본 추첨보다 먼저다. τ 이상 건은 표본 모집단에서 뺀다(interfaces.md > 7.4)
- 표본 추첨은 호출마다 만든 `random.Random(rng_seed)`만 쓴다. 전역 `random`을 쓰면
  실험 재현성이 깨진다(policies.md > 9.3). 운영 워커는 시드 없이 호출한다
"""

import math
import random
from collections.abc import Sequence

from src.interfaces.exceptions import RoutingConfigError
from src.interfaces.types import DetectionResult, RoutingDecision
from src.shared.models.enums import RoutedReason


def check_policy(threshold: float, sample_rate: float) -> None:
    """τ·r이 0.0~1.0 밖이면 `RoutingConfigError`."""
    for name, value in (("threshold", threshold), ("sample_rate", sample_rate)):
        if not (math.isfinite(value) and 0.0 <= value <= 1.0):
            raise RoutingConfigError(f"{name}={value} must be within 0.0~1.0")


class ThresholdSampleRouter:
    """score >= τ → threshold, 나머지 중 비율 r → sample, 그 외 none."""

    def route(
        self,
        results: Sequence[DetectionResult],
        threshold: float,
        sample_rate: float,
        rng_seed: int | None = None,
    ) -> list[RoutingDecision]:
        check_policy(threshold, sample_rate)
        rng = random.Random(rng_seed)
        decisions: list[RoutingDecision] = []
        for r in results:
            if r["score"] >= threshold:
                reason = RoutedReason.THRESHOLD
            elif rng.random() < sample_rate:
                reason = RoutedReason.SAMPLE
            else:
                reason = RoutedReason.NONE
            decisions.append(
                {
                    "trace_id": r["trace_id"],
                    "to_stage2": reason != RoutedReason.NONE,
                    "reason": reason.value,
                }
            )
        return decisions
