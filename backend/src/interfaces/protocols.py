"""인터페이스 8종 — docs/specs/interfaces.md > 5. 인터페이스 상세.

모두 동기 메서드이고, 추론 비용이 드는 메서드는 리스트(배치)만 받는다(1.1 설계 방침).
구현체는 DB·네트워크 상태를 직접 건드리지 않으며(LLMClient·Notifier 제외), 모델 적재는
생성자에서 끝낸다. 구현체 선택은 설정으로만 한다(ADR-024).
"""

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from src.interfaces.types import (
    DetectionResult,
    DriftVerdict,
    EvalInput,
    JudgeResult,
    LLMMessage,
    LLMResponse,
    NotificationPayload,
    RoutingDecision,
    TokenUsage,
    WindowStats,
)

# 7.1 입력 제약 — 배치 크기 상한. 초과 시 호출자가 분할한다.
DETECTOR_MAX_BATCH = 16
JUDGE_MAX_BATCH = 50
EMBEDDER_MAX_BATCH = 64


@runtime_checkable
class Detector(Protocol):
    """1단계 경량 환각 탐지 (5.1)."""

    @property
    def name(self) -> str:
        """evaluations.evaluator_key. "{모델명}-{서빙형식}", 100자 이내."""
        ...

    def detect_batch(self, inputs: Sequence[EvalInput]) -> list[DetectionResult]:
        """1~16건을 검사해 같은 길이·순서로 돌려준다. score는 높을수록 환각 의심.

        Raises:
            DetectorInputError: 빈 리스트, 빈 answer, 배치 크기 초과
            DetectorInferenceError: 추론 실패
        """
        ...


@runtime_checkable
class Judge(Protocol):
    """2단계 LLM 정밀 채점 (5.2)."""

    @property
    def name(self) -> str:
        """evaluations.evaluator_key. 채점 모델과 채점 프롬프트 버전을 함께 담는다."""
        ...

    def judge_batch(
        self, inputs: Sequence[EvalInput], use_batch_api: bool = False
    ) -> list[JudgeResult]:
        """1~50건을 채점한다. score는 높을수록 품질 좋음(stage 1과 반대 방향).

        Raises:
            LLMRateLimitError / LLMTransientError: 재시도 가능
            LLMPermanentError / BudgetExceededError: 재시도 금지
            JudgeParseError: 1회 재시도 후에도 구조화 실패
        """
        ...


@runtime_checkable
class Router(Protocol):
    """2단 검사 라우팅 판정 (5.3)."""

    def route(
        self,
        results: Sequence[DetectionResult],
        threshold: float,
        sample_rate: float,
        rng_seed: int | None = None,
    ) -> list[RoutingDecision]:
        """score >= threshold → "threshold", 나머지 중 비율 sample_rate → "sample", 그 외 "none".

        임계값 판정이 표본 추첨보다 먼저이고, 임계값 선택 건은 표본 모집단에서 뺀다.

        Raises:
            RoutingConfigError: τ 또는 r이 0.0~1.0 범위를 벗어남
        """
        ...


@runtime_checkable
class DriftDetector(Protocol):
    """시간 창 기반 드리프트 판정 (5.4)."""

    @property
    def name(self) -> str:
        """quality_windows.detector_name. DriftDetectorName 값."""
        ...

    @property
    def required_metric(self) -> str:
        """이 판정기가 쓰는 지표. DriftMetric 값."""
        ...

    def judge(
        self,
        current: WindowStats,
        baseline: Sequence[WindowStats],
        config: dict[str, float] | None = None,
    ) -> DriftVerdict:
        """기준 구간 대비 현재 창의 저하를 판정한다. 표본 부족은 예외가 아니라 deferred=True.

        Raises:
            DriftConfigError: 필수 설정 누락·범위 위반
            DriftInputError: required_metric에 필요한 필드 누락
        """
        ...


@runtime_checkable
class Embedder(Protocol):
    """응답 임베딩 생성 (5.5)."""

    @property
    def name(self) -> str:
        """embeddings.model_name."""
        ...

    @property
    def dimension(self) -> int:
        """출력 차원. embeddings.vector VECTOR(n)의 n과 같아야 한다."""
        ...

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """1~64건을 L2 정규화된 벡터로 바꾼다.

        Raises:
            DetectorInputError: 빈 입력
            EmbeddingError: 적재·추론 실패
        """
        ...


@runtime_checkable
class LLMClient(Protocol):
    """제공자 독립 LLM 호출 (5.6). 재시도는 하지 않고 예외를 분류해서 올린다."""

    def complete(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        max_tokens: int,
        temperature: float = 0.0,
        timeout_sec: int | None = None,
    ) -> LLMResponse:
        """Raises: LLMRateLimitError · LLMTransientError · LLMPermanentError ·
        BudgetExceededError."""
        ...

    def complete_with_tools(
        self,
        messages: Sequence[LLMMessage],
        model: str,
        tools: Sequence[dict[str, Any]],
        max_tokens: int,
        timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        """에이전트 루프 전용. 반환 구조는 문서 5.6과 같다.

        {"kind": "tool_use", "tool_name": str, "tool_args": dict, "usage": TokenUsage}
        {"kind": "final", "text": str, "usage": TokenUsage}
        """
        ...


@runtime_checkable
class CostCalculator(Protocol):
    """단가표 기반 비용 계산 (5.7)."""

    @property
    def pricing_version(self) -> str:
        """적용 중인 단가표 버전 이름. versions(kind='pricing')와 대응."""
        ...

    def calculate(
        self,
        model: str,
        usage: TokenUsage,
        batch_api: bool = False,
        cached_input_tokens: int = 0,
    ) -> float:
        """USD 비용(0 이상, 소수점 6자리). 단가표에 없는 모델은 0이 아니라 예외.

        Raises:
            PricingNotFoundError: 단가표에 모델이 없음
        """
        ...


@runtime_checkable
class Notifier(Protocol):
    """인시던트 알림 발송 (5.8). 중복 억제는 호출자 책임."""

    @property
    def channel(self) -> str:
        """notifications.channel. NotificationChannel 값."""
        ...

    def send(self, payload: NotificationPayload) -> None:
        """Raises: NotificationTransientError · NotificationPermanentError."""
        ...
