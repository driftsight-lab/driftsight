"""1단계 탐지 구현체 — interfaces.md > 5.1 Detector.

점수 정의는 model/src/evaluate/score_ragtruth.py와 같다.
"""

from pathlib import Path

import numpy as np
import pytest

from src.interfaces.exceptions import DetectorInputError, DetectorLoadError
from src.interfaces.types import EvalInput
from src.worker.detector import (
    LettuceDetectOnnxDetector,
    build_prompt,
    evaluator_key,
    hallucination_spans,
    response_score,
)

# 저장소 루트 models/ — model-registry.md 4장 2-1 절차로 만든 로컬 ONNX (Git 제외)
ONNX_DIR = Path(__file__).resolve().parents[3] / "models" / "lettucedetect-onnx"


def _logits(hallucinated: list[bool]) -> np.ndarray:
    return np.array([[0.0, 3.0] if h else [3.0, 0.0] for h in hallucinated])


def test_prompt_follows_ragtruth_qa_format() -> None:
    prompt = build_prompt(
        "Who?",
        [{"doc_id": "a", "text": "A.", "score": 1.0}, {"doc_id": "b", "text": "B.", "score": 0.5}],
    )
    assert prompt == (
        "Briefly answer the following question:\nWho?\n"
        "Bear in mind that your response should be strictly based on the following two passages:\n"
        "passage 1:A.\n\npassage 2:B.\n\n"
        "In case the passages do not contain the necessary information to answer the question, "
        'please reply with: "Unable to answer based on given passages."\noutput:'
    )


def test_prompt_with_no_context_does_not_fail() -> None:
    assert "following zero passages:\nIn case" in build_prompt("Q", [])


def test_score_is_max_hallucination_prob_over_answer_tokens() -> None:
    logits = _logits([True, False, True])  # 0번은 프롬프트 토큰 — 답변이 아니므로 무시
    mask = np.array([False, True, True])
    expected = float(np.exp(3) / (np.exp(3) + 1))

    assert response_score(logits, mask) == pytest.approx(expected)
    assert response_score(logits, np.zeros(3, dtype=bool)) == 0.0


def test_spans_merge_adjacent_flagged_answer_tokens() -> None:
    answer = "Paris is big and old"
    offsets = np.array([[0, 0], [0, 5], [5, 8], [8, 12], [12, 16], [16, 20]])
    mask = np.array([False, True, True, True, True, True])
    logits = _logits([True, False, True, True, False, True])

    spans = hallucination_spans(logits, mask, offsets, answer)

    assert spans == [
        {"start": 5, "end": 12, "text": " is big"},
        {"start": 16, "end": 20, "text": " old"},
    ]


def test_evaluator_key_includes_revision_and_format() -> None:
    key = evaluator_key("bbd77832f52f9bd87546a3924c032467921f5c34", "onnx-fp32")
    assert key == "lettucedetect-modernbert-base-bbd7783-onnx-fp32"


def test_missing_model_dir_raises_load_error(tmp_path: Path) -> None:
    with pytest.raises(DetectorLoadError):
        LettuceDetectOnnxDetector(tmp_path / "nope", "x")


def _item(answer: str = "Paris.") -> EvalInput:
    return {"trace_id": "t" * 32, "question": "Capital?", "answer": answer, "contexts": []}


@pytest.mark.parametrize("inputs", [[], [_item()] * 17, [_item(""), _item()]])
def test_rejects_bad_batch(inputs: list[EvalInput]) -> None:
    detector = object.__new__(LettuceDetectOnnxDetector)  # 모델 없이 입력 검증만 확인
    with pytest.raises(DetectorInputError):
        detector.detect_batch(inputs)


@pytest.mark.skipif(not ONNX_DIR.exists(), reason="local LettuceDetect ONNX not exported")
def test_real_model_keeps_order_and_score_range() -> None:
    detector = LettuceDetectOnnxDetector(ONNX_DIR, "lettucedetect-test")
    contexts = [{"doc_id": "d", "text": "Paris is the capital of France.", "score": 1.0}]
    inputs: list[EvalInput] = [
        {"trace_id": "a" * 32, "question": "Capital?", "answer": "Paris.", "contexts": contexts},
        {
            "trace_id": "b" * 32,
            "question": "Capital?",
            "answer": "The capital is Berlin, founded in 1066 by Romans.",
            "contexts": contexts,
        },
    ]

    results = detector.detect_batch(inputs)

    assert [r["trace_id"] for r in results] == ["a" * 32, "b" * 32]
    assert all(0.0 <= r["score"] <= 1.0 for r in results)
    assert results[1]["score"] > results[0]["score"]
    for r, item in zip(results, inputs, strict=True):
        assert all(item["answer"][s["start"] : s["end"]] == s["text"] for s in r["spans"])
