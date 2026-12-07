"""드리프트 판정기 계약 — docs/specs/interfaces.md > 2.1 `WindowStats`·`DriftVerdict`, 5.4 DriftDetector.

backend `src/interfaces/`와 같은 구조를 model 쪽에 둔다. backend와 model의 최상위 패키지
이름이 둘 다 `src`라 backend 코드를 import할 수 없기 때문이다. 필드·코드값은 interfaces.md와
1:1로 맞춘다.
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import NotRequired, Protocol, TypedDict, runtime_checkable

MIN_SAMPLES = 30  # policies.md > 3.4 — 표본 30건 미만 판정 보류
MIN_BASELINE = 12  # policies.md > 3.4 — baseline 정상 창 12개(5분 창 기준 1시간)


class DriftMetric(StrEnum):
    """quality_windows.metric과 같은 값."""

    QUALITY_SCORE = "quality_score"
    HALLUCINATION_RATE = "hallucination_rate"
    EMBEDDING_DISTANCE = "embedding_distance"


class DriftDetectorName(StrEnum):
    """quality_windows.detector_name과 같은 값."""

    FIXED_THRESHOLD = "fixed_threshold"
    KS_TEST = "ks_test"
    EMBEDDING_DISTANCE = "embedding_distance"


class WindowStats(TypedDict):
    """시간 창 1개의 집계. 창 배분 기준은 `traces.started_at`이다(erd.md 1장)."""

    window_start: str
    window_end: str
    sample_count: int
    scores: Sequence[float]  # 품질 점수(stage 2가 있으면 그 값, 없으면 1 − stage 1)
    hallucination_rate: float
    embeddings: NotRequired[Sequence[Sequence[float]]]


class DriftVerdict(TypedDict):
    is_drift: bool
    drift_score: float | None  # 보류면 None
    deferred: bool  # True이면 is_drift는 반드시 False
    detail: str


class DriftConfigError(ValueError):
    """필수 설정 누락 또는 범위 위반."""


class DriftInputError(ValueError):
    """required_metric에 필요한 필드가 WindowStats에 없음."""


@runtime_checkable
class DriftDetector(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def required_metric(self) -> str: ...

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict: ...


def deferred(detail: str) -> DriftVerdict:
    return {"is_drift": False, "drift_score": None, "deferred": True, "detail": detail}


def check_min_baseline(value: int) -> int:
    """baseline 최소 창 수. 창 길이를 바꾸면 비례 조정한다(policies.md > 3.4)."""
    if value < 1:
        raise DriftConfigError(f"min_baseline must be >= 1, got {value}")
    return value
