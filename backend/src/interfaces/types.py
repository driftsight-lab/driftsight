"""공유 데이터 타입·코드값 — docs/specs/interfaces.md > 2. 공통 타입 정의.

두 파트(AI-SVC·AI-MDL)가 맞닿는 지점의 입출력 구조다. 값과 필드는 문서와 1:1로 맞춘다.
Enum 값은 erd.md > 8. 코드값(DB CHECK)과 같아야 한다(tests/interfaces에서 대조).
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Literal, NotRequired, TypedDict


class TokenUsage(TypedDict):
    input_tokens: int  # 0 이상
    output_tokens: int  # 0 이상


class RetrievedDoc(TypedDict):
    """RAG 검색으로 가져온 근거 문서 1건. traces.contexts의 원소와 같은 구조."""

    doc_id: str
    text: str
    score: float  # 검색 유사도. 검색기마다 척도가 달라 범위 제한 없음


class EvalInput(TypedDict):
    """검사 대상 1건. 1·2단계가 같은 입력 구조를 쓴다."""

    trace_id: str  # OTel trace id (hex 32자리)
    question: str
    answer: str  # 빈 문자열 금지
    contexts: Sequence[RetrievedDoc]  # 검색 실패 시 빈 리스트 허용


class HallucinationSpan(TypedDict):
    """응답 안에서 근거로 뒷받침되지 않는 구간. evaluations.hallucination_spans의 원소."""

    start: int  # 0-based, 포함
    end: int  # exclusive
    text: str  # answer[start:end]와 반드시 일치


class DetectionResult(TypedDict):
    """1단계 탐지 결과. score는 0.0(clean)~1.0(의심) — 라우팅 score >= τ와 같은 방향."""

    trace_id: str
    score: float
    spans: Sequence[HallucinationSpan]
    latency_ms: int  # 배치 분할 시 건당 환산


class JudgeResult(TypedDict):
    """2단계 LLM 채점 결과. score는 0.0(bad)~1.0(good) — stage 1과 방향이 반대."""

    trace_id: str
    score: float
    label: str  # EvalLabel 값
    reason: str  # evaluations.reason_text
    usage: TokenUsage
    cost_usd: float  # 0 이상, CostCalculator로 계산
    latency_ms: int


class RoutingDecision(TypedDict):
    """2단 라우팅 판정 결과."""

    trace_id: str
    to_stage2: bool
    reason: str  # RoutedReason 값


class WindowStats(TypedDict):
    """시간 창 1개의 집계. 창 배분 기준은 traces.started_at이다(ADR-029)."""

    window_start: str  # ISO 8601 UTC
    window_end: str  # ISO 8601 UTC
    sample_count: int  # traces 기준
    scores: Sequence[float]  # 변환 후 품질 점수(stage 2 또는 1 - stage 1)
    hallucination_rate: float  # 0.0~1.0
    embeddings: NotRequired[Sequence[Sequence[float]]]  # 임베딩 거리 판정기용


class DriftVerdict(TypedDict):
    """드리프트 판정 결과. quality_windows에 저장된다."""

    is_drift: bool
    drift_score: float | None  # 보류 시 None
    deferred: bool  # True이면 is_drift는 반드시 False
    detail: str


class LLMMessage(TypedDict):
    role: str  # "system" | "user" | "assistant"
    content: str


class LLMResponse(TypedDict):
    text: str
    model: str  # 실제 응답한 모델 식별자
    usage: TokenUsage
    latency_ms: int


class ToolUseResponse(TypedDict):
    """LLMClient.complete_with_tools — 도구 호출 요청(5.6)."""

    kind: Literal["tool_use"]
    tool_name: str
    tool_args: dict[str, Any]
    usage: TokenUsage


class FinalResponse(TypedDict):
    """LLMClient.complete_with_tools — 최종 응답(5.6)."""

    kind: Literal["final"]
    text: str
    usage: TokenUsage


ToolCallResponse = ToolUseResponse | FinalResponse


class NotificationPayload(TypedDict):
    """알림 1건. 채널 구현체가 각자의 형식으로 변환한다. notifications.payload"""

    title: str
    summary: str
    cause_candidate: NotRequired[str]
    evidence: NotRequired[str]
    console_url: str
    dedup_key: str


class RoutedReason(StrEnum):
    """evaluations.routed_reason과 같은 값."""

    THRESHOLD = "threshold"  # 1단계 점수가 τ 이상
    SAMPLE = "sample"  # 무작위 표본(비율 r)
    NONE = "none"  # 2단계로 보내지 않음


class EvalLabel(StrEnum):
    """evaluations.label과 같은 값."""

    SUPPORTED = "SUPPORTED"
    HALLUCINATED = "HALLUCINATED"
    UNVERIFIABLE = "UNVERIFIABLE"


class DriftMetric(StrEnum):
    """quality_windows.metric과 같은 값."""

    QUALITY_SCORE = "quality_score"
    HALLUCINATION_RATE = "hallucination_rate"
    EMBEDDING_DISTANCE = "embedding_distance"


class DriftDetectorName(StrEnum):
    """DriftDetector 전용 식별자. quality_windows.detector_name과 같은 값.

    Detector(1단계 탐지 모델)의 name(evaluator_key)과는 별개다.
    """

    FIXED_THRESHOLD = "fixed_threshold"
    KS_TEST = "ks_test"
    EMBEDDING_DISTANCE = "embedding_distance"


class NotificationChannel(StrEnum):
    """notifications.channel과 같은 값."""

    SLACK = "slack"
    EMAIL = "email"
