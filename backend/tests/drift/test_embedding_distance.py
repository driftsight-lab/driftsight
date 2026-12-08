"""임베딩 거리 판정기 — 판정 규칙(ADR-029)과 DriftVerdict 불변식(interfaces.md > 7.4).

공통 계약 테스트 `check_drift_detector`는 임베딩이 있는 창으로 이 판정기도 검사한다.
DriftVerdict 불변식은 경계 사례마다 여기서도 따로 검사한다.
"""

import copy
import math
import random
import time

import pytest

from src.drift.detectors import REGISTRY, build_bindings
from src.drift.embedding_distance import EmbeddingDistanceDetector
from src.drift.settings import DriftSettings
from src.interfaces.exceptions import DriftConfigError, DriftInputError
from src.interfaces.protocols import DriftDetector
from src.interfaces.types import DriftDetectorName, DriftMetric, WindowStats
from tests.interfaces.contract import check_drift_detector

DIM = 384  # all-MiniLM-L6-v2 (erd.md > embeddings)
CFG = {"threshold": 0.1}


def unit(*pairs: tuple[int, float], dim: int = DIM) -> list[float]:
    """지정한 성분만 값이 있는 L2 정규화 벡터."""
    v = [0.0] * dim
    for i, x in pairs:
        v[i] = x
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


def win(
    vectors: list[list[float]] | None, count: int | None = None, start: str = "00:00"
) -> WindowStats:
    stats: WindowStats = {
        "window_start": f"2026-12-01T{start}:00Z",
        "window_end": "2026-12-01T00:05:00Z",
        "sample_count": (len(vectors) if vectors is not None else 0) if count is None else count,
        "scores": [0.9] * (count if count is not None else len(vectors or [])),
        "hallucination_rate": 0.0,
    }
    if vectors is not None:
        stats["embeddings"] = vectors
    return stats


E0 = unit((0, 1.0))
BASE = [win([E0] * 40) for _ in range(12)]


def check_verdict_invariants(verdict: dict[str, object]) -> None:
    # interfaces.md > 7.4 — deferred이면 is_drift=False·drift_score=None
    if verdict["deferred"]:
        assert verdict["is_drift"] is False and verdict["drift_score"] is None
    else:
        score = verdict["drift_score"]
        assert isinstance(score, float) and 0.0 <= score <= 2.0


def test_protocol_and_identifiers() -> None:
    det = EmbeddingDistanceDetector()
    assert isinstance(det, DriftDetector)
    assert det.name == DriftDetectorName.EMBEDDING_DISTANCE == "embedding_distance"
    assert det.required_metric == DriftMetric.EMBEDDING_DISTANCE == "embedding_distance"


def test_passes_drift_detector_contract() -> None:
    check_drift_detector(EmbeddingDistanceDetector(), CFG)


def test_same_direction_is_zero_distance() -> None:
    verdict = EmbeddingDistanceDetector().judge(win([E0] * 30), BASE, CFG)
    assert verdict == {**verdict, "is_drift": False, "deferred": False}
    assert verdict["drift_score"] == pytest.approx(0.0, abs=1e-12)
    check_verdict_invariants(dict(verdict))


def test_orthogonal_shift_is_drift() -> None:
    verdict = EmbeddingDistanceDetector().judge(win([unit((1, 1.0))] * 30), BASE, CFG)
    assert verdict["is_drift"] and verdict["drift_score"] == pytest.approx(1.0)
    check_verdict_invariants(dict(verdict))


def test_opposite_direction_is_max_distance() -> None:
    verdict = EmbeddingDistanceDetector().judge(win([unit((0, -1.0))] * 30), BASE, CFG)
    assert verdict["drift_score"] == pytest.approx(2.0)
    check_verdict_invariants(dict(verdict))


def test_distance_uses_centroids() -> None:
    # 현재 창 절반은 e0, 절반은 e1 → 중심 (0.5, 0.5), baseline 중심 e0 → cos = 1/√2
    current = win([E0] * 15 + [unit((1, 1.0))] * 15)
    verdict = EmbeddingDistanceDetector().judge(current, BASE, {"threshold": 0.0})
    assert verdict["drift_score"] == pytest.approx(1 - 1 / math.sqrt(2))


def test_baseline_centroid_is_pooled_over_all_embeddings() -> None:
    # 창 크기 가중: 창 중심의 평균이 아니라 전체 임베딩 평균
    e1 = unit((1, 1.0))
    base = [win([e1] * 30)] + [win([E0] * 90) for _ in range(11)]
    verdict = EmbeddingDistanceDetector().judge(win([E0] * 30), base, {"threshold": 0.0})
    ref = [990 / 1020, 30 / 1020]  # 성분 0, 1
    expected = 1 - ref[0] / math.hypot(*ref)
    assert verdict["drift_score"] == pytest.approx(expected)


def test_threshold_boundary_is_exclusive() -> None:
    det = EmbeddingDistanceDetector()
    current = win([unit((1, 1.0))] * 30)
    assert not det.judge(current, BASE, {"threshold": 1.0})["is_drift"]
    assert det.judge(current, BASE, {"threshold": 0.999})["is_drift"]


@pytest.mark.parametrize("config", [None, {}, {"alpha": 0.01}])
def test_requires_threshold(config: dict[str, float] | None) -> None:
    with pytest.raises(DriftConfigError):
        EmbeddingDistanceDetector().judge(win([E0] * 30), BASE, config)


@pytest.mark.parametrize("threshold", [-0.1, 2.1, math.nan])
def test_rejects_threshold_out_of_range(threshold: float) -> None:
    with pytest.raises(DriftConfigError):
        EmbeddingDistanceDetector().judge(win([E0] * 30), BASE, {"threshold": threshold})


@pytest.mark.parametrize(
    ("current", "baseline"),
    [
        (win([E0] * 29), BASE),  # 표본 30건 미만
        (win([E0] * 30), BASE[:11]),  # baseline 창 12개 미만
        (win([E0] * 30), []),  # baseline 없음
        (win([E0] * 29, count=100), BASE),  # 현재 창 임베딩 30개 미만
        (win([E0] * 30), [win([E0] * 2, count=40) for _ in range(12)]),  # baseline 임베딩 24개
    ],
)
def test_defers_when_too_few(current: WindowStats, baseline: list[WindowStats]) -> None:
    verdict = EmbeddingDistanceDetector().judge(current, baseline, CFG)
    assert verdict == {**verdict, "is_drift": False, "drift_score": None, "deferred": True}
    check_verdict_invariants(dict(verdict))


def test_missing_embeddings_field_is_input_error() -> None:
    det = EmbeddingDistanceDetector()
    with pytest.raises(DriftInputError):
        det.judge(win(None, count=40), BASE, CFG)
    with pytest.raises(DriftInputError):
        det.judge(win([E0] * 30), [*BASE[:11], win(None, count=40)], CFG)


def test_defers_before_checking_embeddings_field() -> None:
    # 표본 부족·baseline 부족은 임베딩 필드 검사보다 먼저 보류로 끝난다
    det = EmbeddingDistanceDetector()
    assert det.judge(win(None, count=10), BASE, CFG)["deferred"]
    assert det.judge(win(None, count=40), [], CFG)["deferred"]


def test_dimension_mismatch_is_input_error() -> None:
    det = EmbeddingDistanceDetector()
    with pytest.raises(DriftInputError):
        det.judge(win([unit((0, 1.0), dim=8)] * 30), BASE, CFG)
    with pytest.raises(DriftInputError):
        det.judge(win([E0] * 29 + [unit((0, 1.0), dim=8)]), BASE, CFG)


def test_zero_norm_centroid_is_input_error() -> None:
    current = win([E0] * 15 + [unit((0, -1.0))] * 15)  # 서로 상쇄 → 중심 0 벡터
    with pytest.raises(DriftInputError):
        EmbeddingDistanceDetector().judge(current, BASE, CFG)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("where", ["current", "baseline"])
def test_non_finite_embedding_is_input_error(bad: float, where: str) -> None:
    # NaN이 max(0.0, nan) = 0.0으로 바뀌어 정상 창(drift_score 0.0)으로 기록되면 안 된다
    broken = [bad] + E0[1:]
    current = win([broken] + [E0] * 29) if where == "current" else win([E0] * 30)
    baseline = [win([broken] + [E0] * 39)] + BASE[1:] if where == "baseline" else BASE
    with pytest.raises(DriftInputError):
        EmbeddingDistanceDetector().judge(current, baseline, CFG)


def test_opposite_infinities_in_one_component_is_input_error() -> None:
    current = win([[math.inf] + E0[1:], [-math.inf] + E0[1:]] + [E0] * 28)
    with pytest.raises(DriftInputError):
        EmbeddingDistanceDetector().judge(current, BASE, CFG)


def test_does_not_mutate_inputs() -> None:
    current, baseline = win([unit((1, 1.0))] * 30), copy.deepcopy(BASE)
    before = copy.deepcopy((current, baseline))
    EmbeddingDistanceDetector().judge(current, baseline, CFG)
    assert (current, baseline) == before


def test_same_input_same_output() -> None:
    det = EmbeddingDistanceDetector()
    current = win([E0] * 15 + [unit((1, 1.0))] * 15)
    assert det.judge(current, BASE, CFG) == det.judge(current, BASE, CFG)


def test_judge_within_100ms() -> None:
    # interfaces.md > 7.3 — 창 1개 기준 100ms. 창당 ≈150건 × baseline 12창 × 384차원
    rng = random.Random(0)

    def rand_unit() -> list[float]:
        v = [rng.gauss(0, 1) for _ in range(DIM)]
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v]

    base = [win([rand_unit() for _ in range(150)]) for _ in range(12)]
    current = win([rand_unit() for _ in range(150)])
    det = EmbeddingDistanceDetector()
    det.judge(current, base, CFG)  # 예열
    started = time.perf_counter()
    det.judge(current, base, CFG)
    assert time.perf_counter() - started < 0.1


def test_registered_with_threshold_from_settings() -> None:
    # Monitor가 WindowStats.embeddings를 채우므로 등록한다. 임계값은 설정으로만 받는다
    settings = DriftSettings(
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",  # type: ignore[arg-type]
        drift_detectors="embedding_distance:embedding_distance",
        drift_incident_detector="embedding_distance:embedding_distance",
        drift_embedding_threshold=0.15,
    )
    (binding,) = build_bindings(settings, REGISTRY)
    assert isinstance(binding.detector, EmbeddingDistanceDetector)
    assert binding.pair == ("embedding_distance", "embedding_distance")
    assert binding.config == {"threshold": 0.15}
