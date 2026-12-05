"""1단계 탐지 구현체 — LettuceDetect(ModernBERT 토큰 분류) ONNX, interfaces.md > 5.1 Detector.

점수·토큰화는 AI-MDL 평가 코드(`model/src/evaluate/score_ragtruth.py`)와 같다. 다르면 오프라인
τ·r 격자 결과(RAGTruth)와 운영 τ를 비교할 수 없다.

- 입력: `tokenizer(prompt, answer, truncation="only_first", max_length=4096)` — 문맥 쪽만 자른다
- 점수: 답변 토큰별 "환각" 클래스 확률(softmax)의 최댓값. 0.0(clean)~1.0(의심)
- 구간: 답변 토큰 중 argmax가 환각인 토큰을 이어 붙인 문자 구간
- 프롬프트: RAGTruth QA 형식(모델 학습 입력 형식)으로 질문과 검색 문서를 묶는다
"""

import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from src.interfaces.exceptions import (
    DetectorInferenceError,
    DetectorInputError,
    DetectorLoadError,
)
from src.interfaces.types import DetectionResult, EvalInput, HallucinationSpan, RetrievedDoc

MAX_BATCH = 16  # interfaces.md > 5.1 입력 제약
MAX_LENGTH = 4096  # model/configs/models/lettucedetect.yaml max_length
HALLUCINATED = 1  # 토큰 분류 라벨: 0 = supported, 1 = hallucinated

_NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def build_prompt(question: str, contexts: Sequence[RetrievedDoc]) -> str:
    """RAGTruth QA 프롬프트 형식. 검색 실패(빈 문맥)도 예외 없이 만든다(interfaces.md > 5.1)."""
    n = len(contexts)
    count = _NUMBER_WORDS[n] if n < len(_NUMBER_WORDS) else str(n)
    noun = "passage" if n == 1 else "passages"
    passages = "".join(f"passage {i}:{doc['text']}\n\n" for i, doc in enumerate(contexts, 1))
    return (
        f"Briefly answer the following question:\n{question}\n"
        f"Bear in mind that your response should be strictly based on the following "
        f"{count} {noun}:\n{passages}"
        "In case the passages do not contain the necessary information to answer the question, "
        'please reply with: "Unable to answer based on given passages."\noutput:'
    )


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return np.asarray(exp / exp.sum(axis=-1, keepdims=True))


def response_score(logits: np.ndarray, answer_mask: np.ndarray) -> float:
    """답변 토큰 환각 확률 최댓값 — `score_ragtruth.response_score`와 같은 정의."""
    if not answer_mask.any():
        return 0.0
    return float(_softmax(logits[answer_mask])[:, HALLUCINATED].max())


def hallucination_spans(
    logits: np.ndarray,
    answer_mask: np.ndarray,
    offsets: np.ndarray,
    answer: str,
) -> list[HallucinationSpan]:
    """argmax가 환각인 답변 토큰을 연속 구간으로 묶는다. 오프셋은 `answer` 기준 문자 위치."""
    flagged = answer_mask & (logits.argmax(axis=-1) == HALLUCINATED)
    spans: list[HallucinationSpan] = []
    start = end = -1
    for i in range(len(flagged) + 1):
        if i < len(flagged) and flagged[i]:
            s, e = int(offsets[i][0]), int(offsets[i][1])
            start, end = (s, e) if start < 0 else (start, e)
            continue
        if start >= 0 and end > start:
            spans.append({"start": start, "end": end, "text": answer[start:end]})
        start = end = -1
    return spans


class LettuceDetectOnnxDetector:
    """`onnx_dir`에 `model.onnx`와 토크나이저 파일이 있어야 한다(model-registry.md > 2)."""

    def __init__(self, onnx_dir: Path, name: str, *, max_length: int = MAX_LENGTH) -> None:
        self._name = name
        self._max_length = max_length
        try:
            import onnxruntime as ort
            from transformers import AutoTokenizer

            self._tokenizer: Any = AutoTokenizer.from_pretrained(str(onnx_dir))
            self._session = ort.InferenceSession(
                str(onnx_dir / "model.onnx"), providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise DetectorLoadError(f"detector load failed: {onnx_dir}") from exc
        self._input_names = {i.name for i in self._session.get_inputs()}

    @property
    def name(self) -> str:
        return self._name

    def detect_batch(self, inputs: Sequence[EvalInput]) -> list[DetectionResult]:
        if not inputs or len(inputs) > MAX_BATCH:
            raise DetectorInputError(f"detect_batch takes 1~{MAX_BATCH} inputs, got {len(inputs)}")
        if any(not item["answer"] for item in inputs):
            raise DetectorInputError("answer must not be empty")
        started = time.perf_counter()
        try:
            enc = self._tokenizer(
                [build_prompt(i["question"], i["contexts"]) for i in inputs],
                [i["answer"] for i in inputs],
                truncation="only_first",
                max_length=self._max_length,
                padding=True,
                return_offsets_mapping=True,
                return_tensors="np",
            )
            feed = {
                k: np.asarray(v, dtype=np.int64) for k, v in enc.items() if k in self._input_names
            }
            logits = np.asarray(self._session.run(None, feed)[0])
        except Exception as exc:
            raise DetectorInferenceError(f"detector inference failed: {exc}") from exc
        latency_ms = int((time.perf_counter() - started) * 1000 / len(inputs))

        results: list[DetectionResult] = []
        for row, item in enumerate(inputs):
            mask = np.array([sid == 1 for sid in enc.sequence_ids(row)])
            results.append(
                {
                    "trace_id": item["trace_id"],
                    "score": response_score(logits[row], mask),
                    "spans": hallucination_spans(
                        logits[row], mask, enc["offset_mapping"][row], item["answer"]
                    ),
                    "latency_ms": latency_ms,
                }
            )
        return results


def evaluator_key(revision: str, serving_format: str) -> str:
    """`evaluations.evaluator_key` — `{모델명}-{리비전}-{서빙형식}`(model-registry.md > 4)."""
    return f"lettucedetect-modernbert-base-{revision[:7]}-{serving_format}"[:100]
