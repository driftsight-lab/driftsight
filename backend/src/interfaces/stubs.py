"""더미 구현체 — docs/specs/interfaces.md > 9.1.

실제 모델·LLM·외부 채널 없이 파이프라인을 완성하고 테스트하기 위한 구현체다.
모두 계약 테스트(tests/interfaces/contract.py)를 통과해야 한다.
"""

from collections.abc import Sequence
from typing import Any

from src.interfaces.exceptions import DetectorInputError, LLMPermanentError
from src.interfaces.protocols import DETECTOR_MAX_BATCH, EMBEDDER_MAX_BATCH, JUDGE_MAX_BATCH
from src.interfaces.types import (
    DetectionResult,
    DriftDetectorName,
    DriftMetric,
    DriftVerdict,
    EvalInput,
    EvalLabel,
    JudgeResult,
    LLMMessage,
    LLMResponse,
    NotificationChannel,
    NotificationPayload,
    ToolCallResponse,
    WindowStats,
)

# policies.md > 3.4 — 표본 30건 미만이면 판정을 보류한다
MIN_SAMPLES = 30


def _check_batch(inputs: Sequence[EvalInput], limit: int) -> None:
    if not inputs or len(inputs) > limit:
        raise DetectorInputError(f"batch size must be 1..{limit}, got {len(inputs)}")
    if any(not item["answer"] for item in inputs):
        raise DetectorInputError("answer must not be empty")


class StubDetector:
    """고정 점수·빈 구간을 돌려주는 1단계 탐지기."""

    def __init__(self, score: float = 0.1) -> None:
        self._score = score

    @property
    def name(self) -> str:
        return "stub-detector-none"

    def detect_batch(self, inputs: Sequence[EvalInput]) -> list[DetectionResult]:
        _check_batch(inputs, DETECTOR_MAX_BATCH)
        return [
            {"trace_id": item["trace_id"], "score": self._score, "spans": [], "latency_ms": 0}
            for item in inputs
        ]


class StubJudge:
    """고정 점수·이유를 돌려주는 2단계 채점기. LLM을 호출하지 않아 비용은 0이다."""

    def __init__(self, score: float = 0.9, label: str = EvalLabel.SUPPORTED) -> None:
        self._score = score
        self._label = label

    @property
    def name(self) -> str:
        return "stub-judge-v0"

    def judge_batch(
        self, inputs: Sequence[EvalInput], use_batch_api: bool = False
    ) -> list[JudgeResult]:
        _check_batch(inputs, JUDGE_MAX_BATCH)
        return [
            {
                "trace_id": item["trace_id"],
                "score": self._score,
                "label": self._label,
                "reason": "stub",
                "usage": {"input_tokens": 0, "output_tokens": 0},
                "cost_usd": 0.0,
                "latency_ms": 0,
            }
            for item in inputs
        ]


class _FixedDriftDetector:
    _is_drift = False

    @property
    def name(self) -> str:
        return DriftDetectorName.FIXED_THRESHOLD

    @property
    def required_metric(self) -> str:
        return DriftMetric.QUALITY_SCORE

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict:
        if current["sample_count"] < MIN_SAMPLES or not baseline:
            return {"is_drift": False, "drift_score": None, "deferred": True, "detail": "deferred"}
        score = 1.0 if self._is_drift else 0.0
        return {"is_drift": self._is_drift, "drift_score": score, "deferred": False, "detail": ""}


class AlwaysDriftDetector(_FixedDriftDetector):
    """표본이 충분하면 항상 저하로 판정한다. 인시던트 생성·알림 경로 테스트용."""

    _is_drift = True


class NeverDriftDetector(_FixedDriftDetector):
    """항상 정상으로 판정한다."""

    _is_drift = False


class ZeroEmbedder:
    """모든 입력에 같은 단위 벡터(첫 성분 1.0)를 돌려준다. 0 벡터는 정규화 불변식을 깬다."""

    def __init__(self, dimension: int = 384) -> None:
        self._dimension = dimension

    @property
    def name(self) -> str:
        return "zero-embedder"

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts or len(texts) > EMBEDDER_MAX_BATCH or any(not t for t in texts):
            raise DetectorInputError("texts must be 1..64 non-empty strings")
        unit = [1.0] + [0.0] * (self._dimension - 1)
        return [list(unit) for _ in texts]


class RecordedLLMClient:
    """미리 녹화한 응답을 순서대로 재생한다. 비용 없이 채점·에이전트 루프를 테스트한다."""

    def __init__(
        self,
        responses: Sequence[LLMResponse] = (),
        tool_responses: Sequence[ToolCallResponse] = (),
    ) -> None:
        self._responses = list(responses)
        self._tool_responses = list(tool_responses)
        self.calls: list[Sequence[LLMMessage]] = []

    def complete(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        max_tokens: int,
        temperature: float = 0.0,
        timeout_sec: int | None = None,
    ) -> LLMResponse:
        self.calls.append(messages)
        if not self._responses:
            raise LLMPermanentError("no recorded response left")
        return self._responses.pop(0)

    def complete_with_tools(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        tools: Sequence[dict[str, Any]],
        max_tokens: int,
        timeout_sec: int | None = None,
    ) -> ToolCallResponse:
        self.calls.append(messages)
        if not self._tool_responses:
            raise LLMPermanentError("no recorded tool response left")
        return self._tool_responses.pop(0)


class NullNotifier:
    """아무것도 발송하지 않는다. 로컬 개발·오프라인용."""

    @property
    def channel(self) -> str:
        return NotificationChannel.SLACK

    def send(self, payload: NotificationPayload) -> None:
        return None


class CapturingNotifier(NullNotifier):
    """발송 대신 payload를 모아 호출 여부를 검증한다."""

    def __init__(self) -> None:
        self.sent: list[NotificationPayload] = []

    def send(self, payload: NotificationPayload) -> None:
        self.sent.append(payload)
