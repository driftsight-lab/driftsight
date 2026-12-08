"""공통 계약 검사 — interfaces.md > 7.4 불변식 · 9.2 계약 테스트.

구현체(더미·LettuceDetect·자체 모델·판정기 3종 등)는 이 함수들을 통과해야 설정만 바꿔
교체할 수 있다. 새 구현체 테스트에서 `check_*`를 그대로 호출한다.
"""

import copy
import math
from collections.abc import Sequence

import pytest

from src.interfaces.exceptions import DetectorInputError
from src.interfaces.protocols import Detector, DriftDetector, Embedder, Judge
from src.interfaces.types import DriftDetectorName, DriftMetric, EvalInput, EvalLabel, WindowStats


def sample_inputs(n: int) -> list[EvalInput]:
    return [
        {
            "trace_id": f"{i:032x}",
            "question": f"question {i}",
            "answer": f"answer number {i} with some words",
            "contexts": [] if i % 3 == 0 else [{"doc_id": f"d{i}", "text": "ctx", "score": 0.5}],
        }
        for i in range(n)
    ]


def check_detector(detector: Detector, batch: int = 16) -> None:
    assert isinstance(detector, Detector)
    assert 0 < len(detector.name) <= 100
    inputs = sample_inputs(batch)
    before = copy.deepcopy(inputs)

    results = detector.detect_batch(inputs)

    assert inputs == before  # 입력 불변성
    assert [r["trace_id"] for r in results] == [i["trace_id"] for i in inputs]  # 길이·순서
    for item, result in zip(inputs, results, strict=True):
        assert 0.0 <= result["score"] <= 1.0
        assert result["latency_ms"] >= 0
        for span in result["spans"]:
            assert 0 <= span["start"] < span["end"] <= len(item["answer"])
            assert span["text"] == item["answer"][span["start"] : span["end"]]
    with pytest.raises(DetectorInputError):
        detector.detect_batch([])
    with pytest.raises(DetectorInputError):
        detector.detect_batch([{**inputs[0], "answer": ""}])
    with pytest.raises(DetectorInputError):
        detector.detect_batch(sample_inputs(17))


def check_judge(judge: Judge, batch: int = 5) -> None:
    assert isinstance(judge, Judge)
    assert judge.name
    inputs = sample_inputs(batch)

    results = judge.judge_batch(inputs)

    assert [r["trace_id"] for r in results] == [i["trace_id"] for i in inputs]
    for result in results:
        assert 0.0 <= result["score"] <= 1.0
        assert result["label"] in set(EvalLabel)
        assert result["cost_usd"] >= 0.0
        assert result["usage"]["input_tokens"] >= 0 and result["usage"]["output_tokens"] >= 0


UNIT = [1.0] + [0.0] * 383  # 384차원 단위 벡터 (erd.md > embeddings)


def window(sample_count: int, scores: Sequence[float] = (0.9,)) -> WindowStats:
    """표본 수만큼 같은 임베딩을 함께 싣는다. 점수 판정기는 `embeddings`를 쓰지 않는다."""
    return {
        "window_start": "2026-12-01T00:00:00Z",
        "window_end": "2026-12-01T00:05:00Z",
        "sample_count": sample_count,
        "scores": list(scores),
        "hallucination_rate": 0.0,
        "embeddings": [UNIT] * sample_count,
    }


def check_drift_detector(detector: DriftDetector, config: dict[str, float] | None = None) -> None:
    """`config`는 판정기가 기본값 없이 받는 설정(예: 임베딩 거리 `threshold`)이 있을 때만 준다."""
    assert isinstance(detector, DriftDetector)
    assert detector.name in set(DriftDetectorName)
    assert detector.required_metric in set(DriftMetric)
    baseline = [window(100, [0.9] * 100) for _ in range(12)]

    for current, base in ((window(29), baseline), (window(100, [0.9] * 100), [])):
        verdict = detector.judge(current, base, config)
        assert verdict["deferred"] is True  # 표본 부족·기준 없음은 예외가 아니라 보류
        assert verdict["is_drift"] is False and verdict["drift_score"] is None

    verdict = detector.judge(window(100, [0.9] * 100), baseline, config)
    if verdict["deferred"]:
        assert verdict["is_drift"] is False and verdict["drift_score"] is None


def check_embedder(embedder: Embedder, batch: int = 8) -> None:
    assert isinstance(embedder, Embedder)
    texts = [f"text {i}" for i in range(batch)]

    vectors = embedder.embed_batch(texts)

    assert len(vectors) == batch
    for vector in vectors:
        assert len(vector) == embedder.dimension
        assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0, rel_tol=1e-5)
    with pytest.raises(DetectorInputError):
        embedder.embed_batch([])
