"""Drift Monitor 테스트용 판정기 — 이름·지표·판정 결과를 정해 두고 호출 입력을 남긴다."""

from collections.abc import Sequence

from src.interfaces.exceptions import DriftInputError
from src.interfaces.types import DriftVerdict, WindowStats


class FakeDetector:
    def __init__(
        self,
        name: str = "fixed_threshold",
        metric: str = "quality_score",
        *,
        is_drift: bool = False,
        score: float | None = 0.1,
        deferred: bool = False,
        raises: bool = False,
    ) -> None:
        self._name = name
        self._metric = metric
        self._verdict: DriftVerdict = {
            "is_drift": is_drift,
            "drift_score": score,
            "deferred": deferred,
            "detail": "fake",
        }
        self._raises = raises
        self.calls: list[tuple[WindowStats, list[WindowStats], dict[str, float] | None]] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def required_metric(self) -> str:
        return self._metric

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict:
        self.calls.append((current, list(baseline), config))
        if self._raises:
            raise DriftInputError("embeddings missing")
        return self._verdict
