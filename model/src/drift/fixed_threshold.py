"""고정 임계값 판정기 — backend `src/drift/fixed_threshold.py`와 같은 계산식(ADR-029).

- `quality_score`: `drift_score = baseline 평균 점수 − 현재 창 평균 점수` (하락 폭)
- `hallucination_rate`: `drift_score = 현재 창 환각 비율 − baseline 환각 비율` (상승 폭)
- baseline 평균은 창 평균의 평균이 아니라 baseline 표본 전체의 평균이다(창 크기 가중).

backend와 다른 점: baseline 최소 창 수를 `min_baseline` 인자로 받는다(기본 12). 15분 창은
baseline 60분이 창 4개라 12로 고정하면 늘 보류되기 때문이다(policies.md > 3.4 비례 조정).
"""

from collections.abc import Sequence

from src.drift.types import (
    MIN_BASELINE,
    MIN_SAMPLES,
    DriftConfigError,
    DriftDetectorName,
    DriftMetric,
    DriftVerdict,
    WindowStats,
    check_min_baseline,
    deferred,
)

SUPPORTED = (DriftMetric.QUALITY_SCORE, DriftMetric.HALLUCINATION_RATE)


def _threshold(value: float) -> float:
    if not 0.0 <= value <= 1.0:
        raise DriftConfigError(f"threshold must be within [0, 1], got {value}")
    return value


class FixedThresholdDetector:
    def __init__(
        self,
        metric: str = DriftMetric.QUALITY_SCORE,
        threshold: float = 0.3,
        min_baseline: int = MIN_BASELINE,
    ) -> None:
        if metric not in SUPPORTED:
            raise DriftConfigError(f"fixed_threshold does not support metric {metric!r}")
        self._metric = DriftMetric(metric)
        self._threshold = _threshold(threshold)
        self._min_baseline = check_min_baseline(min_baseline)

    @property
    def name(self) -> str:
        return DriftDetectorName.FIXED_THRESHOLD

    @property
    def required_metric(self) -> str:
        return self._metric

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict:
        threshold = _threshold(float((config or {}).get("threshold", self._threshold)))
        if current["sample_count"] < MIN_SAMPLES:
            return deferred(f"sample_count {current['sample_count']} < {MIN_SAMPLES}")
        if len(baseline) < self._min_baseline:
            return deferred(f"baseline {len(baseline)} < {self._min_baseline}")

        if self._metric == DriftMetric.QUALITY_SCORE:
            pooled = [s for w in baseline for s in w["scores"]]
            if not pooled or not current["scores"]:
                return deferred("no scores")
            reference = sum(pooled) / len(pooled)
            value = sum(current["scores"]) / len(current["scores"])
            delta = reference - value  # 품질 점수는 높을수록 좋다 → 하락 폭
        else:
            total = sum(w["sample_count"] for w in baseline)
            if total == 0:
                return deferred("no baseline samples")
            reference = sum(w["hallucination_rate"] * w["sample_count"] for w in baseline) / total
            value = current["hallucination_rate"]
            delta = value - reference  # 환각 비율은 높을수록 나쁘다 → 상승 폭

        return {
            "is_drift": delta > threshold,
            "drift_score": delta,
            "deferred": False,
            "detail": (
                f"{self._metric}: baseline={reference:.4f} current={value:.4f} "
                f"delta={delta:.4f} threshold={threshold}"
            ),
        }
