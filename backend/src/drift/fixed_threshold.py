"""고정 임계값 판정기 — `AI-MDL` 판정기 인계 전 서비스 쪽 임시 구현(ADR-029, interfaces.md > 5.4).

기준 구간 대비 악화 폭이 임계값을 넘으면 저하로 본다(ADR-029 초기안 "기준 창 평균 대비 변화량").

- `quality_score`: `drift_score = baseline 평균 점수 − 현재 창 평균 점수` (하락 폭)
- `hallucination_rate`: `drift_score = 현재 창 환각 비율 − baseline 환각 비율` (상승 폭)
- baseline 평균은 창 평균의 평균이 아니라 baseline 표본 전체의 평균이다(창 크기 가중).

판정기는 DB를 조회하지 않는 순수 함수다. baseline 구성은 Drift Monitor가 한다.
"""

from collections.abc import Sequence

from src.interfaces.exceptions import DriftConfigError
from src.interfaces.types import DriftDetectorName, DriftMetric, DriftVerdict, WindowStats

MIN_SAMPLES = 30  # policies.md > 3.4
MIN_BASELINE = 12  # policies.md > 3.4 baseline 정상 창 12개
SUPPORTED = (DriftMetric.QUALITY_SCORE, DriftMetric.HALLUCINATION_RATE)


def _deferred(detail: str) -> DriftVerdict:
    return {"is_drift": False, "drift_score": None, "deferred": True, "detail": detail}


def _threshold(value: float) -> float:
    if not 0.0 <= value <= 1.0:
        raise DriftConfigError(f"threshold must be within [0, 1], got {value}")
    return value


class FixedThresholdDetector:
    def __init__(self, metric: str = DriftMetric.QUALITY_SCORE, threshold: float = 0.3) -> None:
        if metric not in SUPPORTED:
            raise DriftConfigError(f"fixed_threshold does not support metric {metric!r}")
        self._metric = DriftMetric(metric)
        self._threshold = _threshold(threshold)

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
            return _deferred(f"sample_count {current['sample_count']} < {MIN_SAMPLES}")
        if len(baseline) < MIN_BASELINE:
            return _deferred(f"baseline {len(baseline)} < {MIN_BASELINE}")

        if self._metric == DriftMetric.QUALITY_SCORE:
            pooled = [s for w in baseline for s in w["scores"]]
            if not pooled or not current["scores"]:
                return _deferred("no scores")
            reference = sum(pooled) / len(pooled)
            value = sum(current["scores"]) / len(current["scores"])
            delta = reference - value  # 품질 점수는 높을수록 좋다 → 하락 폭
        else:
            total = sum(w["sample_count"] for w in baseline)
            if total == 0:
                return _deferred("no baseline samples")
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
