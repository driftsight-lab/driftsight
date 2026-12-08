"""임베딩 거리 판정기 — PR #138 backend `src/drift/embedding_distance.py`와 같은 계산식(ADR-029).

- 대상: `WindowStats.embeddings`. baseline 창들의 임베딩 전체 평균(중심점)과
  현재 창 중심점을 비교한다.
- `drift_score`는 두 중심점의 코사인 거리 `1 − cos`이다(0~2). 임계값을 넘으면 저하.
- 임계값은 기본값 없이 `config["threshold"]`로만 받는다(정상 구간 분위수 보정).
- 같은 `embeddings.model_name`끼리만 비교한다. 거르는 것은 호출자 책임이다.

backend와 다른 점: baseline 최소 창 수를 `min_baseline` 인자로 받는다(기본 12).
"""

import math
from collections.abc import Sequence

from src.drift.types import (
    MIN_BASELINE,
    MIN_SAMPLES,
    DriftConfigError,
    DriftDetectorName,
    DriftInputError,
    DriftMetric,
    DriftVerdict,
    WindowStats,
    check_min_baseline,
    deferred,
)

MIN_EMBEDDINGS = 30  # 최소 표본 수와 같게 둔다
MAX_DISTANCE = 2.0  # 코사인 거리의 최댓값


def _threshold(config: dict[str, float] | None) -> float:
    if not config or "threshold" not in config:
        raise DriftConfigError("embedding_distance requires config['threshold']")
    value = float(config["threshold"])
    if not 0.0 <= value <= MAX_DISTANCE:  # NaN도 여기서 걸린다
        raise DriftConfigError(f"threshold must be within [0, {MAX_DISTANCE}], got {value}")
    return value


def _embeddings(window: WindowStats, role: str) -> Sequence[Sequence[float]]:
    if "embeddings" not in window:
        raise DriftInputError(f"{role} window {window['window_start']} has no embeddings")
    return window["embeddings"]


def _centroid(vectors: Sequence[Sequence[float]]) -> list[float]:
    """모든 벡터의 성분별 평균. 차원이 다른 벡터가 섞이면 `DriftInputError`."""
    dim = len(vectors[0])
    if dim == 0 or any(len(v) != dim for v in vectors):
        raise DriftInputError("embeddings must share one non-zero dimension")
    n = len(vectors)
    try:
        return [math.fsum(col) / n for col in zip(*vectors, strict=True)]
    except (ValueError, OverflowError) as exc:  # 한 성분에 inf와 -inf가 함께 있으면 fsum이 실패
        raise DriftInputError("embeddings contain non-finite values") from exc


def _cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    # NaN·무한대가 섞이면 cos가 NaN이 되고 max(0.0, nan)이 0.0을 돌려 "정상 창"으로 기록된다.
    # 정상 창은 baseline·자동 종료에 쓰이므로 판정 대신 입력 오류로 그 판정기만 건너뛴다
    if not all(math.isfinite(x) for x in (*a, *b)):
        raise DriftInputError("embeddings contain non-finite values")
    norm = math.sqrt(math.sumprod(a, a)) * math.sqrt(math.sumprod(b, b))
    if norm == 0.0:
        raise DriftInputError("centroid has zero norm")
    cos = math.sumprod(a, b) / norm
    return min(MAX_DISTANCE, max(0.0, 1.0 - cos))  # 부동소수 오차로 범위를 벗어나지 않게


class EmbeddingDistanceDetector:
    def __init__(self, min_baseline: int = MIN_BASELINE) -> None:
        self._min_baseline = check_min_baseline(min_baseline)

    @property
    def name(self) -> str:
        return DriftDetectorName.EMBEDDING_DISTANCE

    @property
    def required_metric(self) -> str:
        return DriftMetric.EMBEDDING_DISTANCE

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict:
        threshold = _threshold(config)
        if current["sample_count"] < MIN_SAMPLES:
            return deferred(f"sample_count {current['sample_count']} < {MIN_SAMPLES}")
        if len(baseline) < self._min_baseline:
            return deferred(f"baseline {len(baseline)} < {self._min_baseline}")

        vectors = _embeddings(current, "current")
        pooled = [v for w in baseline for v in _embeddings(w, "baseline")]
        if len(vectors) < MIN_EMBEDDINGS:
            return deferred(f"embeddings {len(vectors)} < {MIN_EMBEDDINGS}")
        if len(pooled) < MIN_EMBEDDINGS:
            return deferred(f"baseline embeddings {len(pooled)} < {MIN_EMBEDDINGS}")

        reference = _centroid(pooled)
        value = _centroid(vectors)
        if len(reference) != len(value):
            raise DriftInputError(
                f"embedding dimension mismatch: baseline {len(reference)} != current {len(value)}"
            )
        distance = _cosine_distance(reference, value)

        return {
            "is_drift": distance > threshold,
            "drift_score": distance,
            "deferred": False,
            "detail": (
                f"embedding_distance: cosine={distance:.6f} threshold={threshold} "
                f"n_current={len(vectors)} n_baseline={len(pooled)}"
            ),
        }
