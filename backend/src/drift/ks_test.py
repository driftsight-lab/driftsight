"""KS 검정 판정기 — 기준 구간과 현재 창의 품질 점수 분포를 비교한다(ADR-029, interfaces.md > 5.4).

- 대상: `quality_score`만. baseline 창들의 `scores`를 합친 표본 1개와 현재 창 `scores`를 비교한다.
- 단측 2표본 KS 검정: 현재 창 점수가 baseline보다 낮아진 쪽(품질 하락)만 본다. `p < alpha`이면 저하.
- `drift_score`는 단측 KS 통계량 D⁺ = max(F_현재 − F_baseline)이다(erd.md quality_windows). 0~1.
- `alpha` 기본값 0.01. 서비스에서는 `DRIFT_KS_ALPHA`(`DriftSettings.drift_ks_alpha`)로 바꾼다.

판정기는 DB를 조회하지 않는 순수 함수다. baseline 구성은 Drift Monitor가 한다.
"""

import math
from collections.abc import Sequence

from scipy.stats import ks_2samp

from src.interfaces.exceptions import DriftConfigError
from src.interfaces.types import DriftDetectorName, DriftMetric, DriftVerdict, WindowStats

MIN_SAMPLES = 30  # policies.md > 3.4
MIN_BASELINE = 12  # policies.md > 3.4 baseline 정상 창 12개
DEFAULT_ALPHA = 0.01


def _deferred(detail: str) -> DriftVerdict:
    return {"is_drift": False, "drift_score": None, "deferred": True, "detail": detail}


def _alpha(value: float) -> float:
    if not 0.0 < value < 1.0:  # NaN도 여기서 걸린다
        raise DriftConfigError(f"alpha must be within (0, 1), got {value}")
    return value


class KsTestDetector:
    def __init__(
        self, metric: str = DriftMetric.QUALITY_SCORE, alpha: float = DEFAULT_ALPHA
    ) -> None:
        if metric != DriftMetric.QUALITY_SCORE:
            raise DriftConfigError(f"ks_test does not support metric {metric!r}")
        self._alpha = _alpha(alpha)

    @property
    def name(self) -> str:
        return DriftDetectorName.KS_TEST

    @property
    def required_metric(self) -> str:
        return DriftMetric.QUALITY_SCORE

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict:
        alpha = _alpha(float((config or {}).get("alpha", self._alpha)))
        if current["sample_count"] < MIN_SAMPLES:
            return _deferred(f"sample_count {current['sample_count']} < {MIN_SAMPLES}")
        if len(baseline) < MIN_BASELINE:
            return _deferred(f"baseline {len(baseline)} < {MIN_BASELINE}")

        pooled = [s for w in baseline for s in w["scores"]]
        scores = list(current["scores"])
        if not pooled or not scores:
            return _deferred("no scores")

        # alternative="greater": F_현재 > F_baseline — 현재 창 점수가 더 낮은 쪽으로 치우침
        result = ks_2samp(scores, pooled, alternative="greater")
        statistic = float(result.statistic)
        pvalue = float(result.pvalue)
        if not (math.isfinite(statistic) and math.isfinite(pvalue)):
            return _deferred(f"ks_test produced non-finite result D={statistic} p={pvalue}")

        return {
            "is_drift": pvalue < alpha,
            "drift_score": statistic,
            "deferred": False,
            "detail": (
                f"quality_score: ks D+={statistic:.4f} p={pvalue:.3g} alpha={alpha} "
                f"n_current={len(scores)} n_baseline={len(pooled)}"
            ),
        }
