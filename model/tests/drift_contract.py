"""DriftDetector 공통 계약 검사 — backend `tests/interfaces/contract.py` `check_drift_detector`와 같다."""

from src.drift.types import DriftDetector, DriftDetectorName, DriftMetric, WindowStats


def window(count: int, scores: list[float] | None = None) -> WindowStats:
    return {
        "window_start": "2026-12-01T00:00:00Z",
        "window_end": "2026-12-01T00:05:00Z",
        "sample_count": count,
        "scores": scores if scores is not None else [0.5] * count,
        "hallucination_rate": 0.0,
    }


def check_drift_detector(detector: DriftDetector) -> None:
    assert isinstance(detector, DriftDetector)
    assert detector.name in set(DriftDetectorName)
    assert detector.required_metric in set(DriftMetric)
    baseline = [window(100, [0.9] * 100) for _ in range(12)]

    for current, base in ((window(29), baseline), (window(100, [0.9] * 100), [])):
        verdict = detector.judge(current, base)
        assert verdict["deferred"] is True  # 표본 부족·기준 없음은 예외가 아니라 보류
        assert verdict["is_drift"] is False and verdict["drift_score"] is None

    verdict = detector.judge(window(100, [0.9] * 100), baseline)
    if verdict["deferred"]:
        assert verdict["is_drift"] is False and verdict["drift_score"] is None
