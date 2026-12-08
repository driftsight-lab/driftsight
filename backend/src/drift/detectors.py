"""판정기 등록 — `DRIFT_DETECTORS` 쌍을 `DriftDetector` 구현체로 만든다(ADR-029).

판정기 구현체는 이름으로 등록한다. 새 구현체는 계약 테스트(interfaces.md > 9.2)를 통과한 뒤
여기에 등록하면 설정만 바꿔 교체할 수 있다.
"""

from collections.abc import Callable
from dataclasses import dataclass

from src.drift.embedding_distance import EmbeddingDistanceDetector
from src.drift.fixed_threshold import FixedThresholdDetector
from src.drift.ks_test import KsTestDetector
from src.drift.settings import DriftSettings, Pair
from src.interfaces.protocols import DriftDetector


@dataclass(frozen=True)
class DetectorBinding:
    """판정기 1종 × 지표 1개. 같은 판정기도 지표가 다르면 다른 바인딩이다."""

    detector: DriftDetector
    config: dict[str, float] | None = None

    @property
    def name(self) -> str:
        return str(self.detector.name)

    @property
    def metric(self) -> str:
        return str(self.detector.required_metric)

    @property
    def pair(self) -> Pair:
        return (self.name, self.metric)


Factory = Callable[[str, DriftSettings], DetectorBinding]  # (metric, settings) → binding


def fixed_threshold(metric: str, settings: DriftSettings) -> DetectorBinding:
    """서비스 쪽 임시 판정기. 임계값은 `DRIFT_THRESHOLD_RATIO`이고 설정 스냅샷으로 남는다."""
    threshold = settings.drift_threshold_ratio
    return DetectorBinding(FixedThresholdDetector(metric, threshold), {"threshold": threshold})


def ks_test(metric: str, settings: DriftSettings) -> DetectorBinding:
    """KS 검정 판정기(`AI-MDL`). 유의수준은 `DRIFT_KS_ALPHA`이고 설정 스냅샷으로 남는다."""
    alpha = settings.drift_ks_alpha
    return DetectorBinding(KsTestDetector(metric, alpha), {"alpha": alpha})


def embedding_distance(metric: str, settings: DriftSettings) -> DetectorBinding:
    """임베딩 거리 판정기(`AI-MDL`). 임계값은 기본값 없이 `DRIFT_EMBEDDING_THRESHOLD`로만 받는다.

    Monitor가 창 집계에 같은 `model_name`의 응답 임베딩을 실어 준다(`DriftMonitor` 참고).
    """
    if settings.drift_embedding_threshold is None:  # 설정 검증이 먼저 막지만 직접 호출을 대비
        raise ValueError("DRIFT_EMBEDDING_THRESHOLD is required for embedding_distance")
    return DetectorBinding(
        EmbeddingDistanceDetector(), {"threshold": settings.drift_embedding_threshold}
    )


REGISTRY: dict[str, Factory] = {
    "fixed_threshold": fixed_threshold,
    "ks_test": ks_test,
    "embedding_distance": embedding_distance,
}


def build_bindings(
    settings: DriftSettings, registry: dict[str, Factory] | None = None
) -> list[DetectorBinding]:
    """설정된 쌍마다 판정기를 만든다. 등록되지 않은 판정기는 기동을 멈춘다."""
    reg = REGISTRY if registry is None else registry
    bindings: list[DetectorBinding] = []
    for name, metric in settings.detector_pairs:
        if name not in reg:
            raise ValueError(f"drift detector {name!r} is not available")
        binding = reg[name](metric, settings)
        if binding.pair != (name, metric):
            raise ValueError(f"detector {name!r} does not judge metric {metric!r}")
        bindings.append(binding)
    return bindings
