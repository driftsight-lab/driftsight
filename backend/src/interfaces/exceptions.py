"""인터페이스 예외 — docs/specs/interfaces.md > 6. 예외 코드.

모든 예외는 PlatformError를 상속하고, 호출자는 retryable로 재시도 여부를 정한다.
"""


class PlatformError(Exception):
    """플랫폼 공통 예외 기반 클래스."""

    retryable: bool = False


# --- Detector / Embedder ---
class DetectorLoadError(PlatformError):
    """1단계 탐지 모델 적재 실패. 가중치·ONNX 파일이 없거나 손상된 경우."""

    retryable = True


class DetectorInputError(PlatformError):
    """검사 입력이 계약을 위반한 경우. 빈 리스트, 빈 answer, 배치 크기 초과."""

    retryable = False


class DetectorInferenceError(PlatformError):
    """추론 중 런타임 오류."""

    retryable = True


class EmbeddingError(PlatformError):
    """임베딩 모델 적재 또는 추론 실패. 호출자는 임베딩 없이 진행한다."""

    retryable = True


# --- Router ---
class RoutingConfigError(PlatformError):
    """τ 또는 r이 0.0~1.0 범위를 벗어남. 기동 시 설정 검증에서 먼저 거른다."""

    retryable = False


# --- DriftDetector ---
class DriftConfigError(PlatformError):
    """필수 설정 누락 또는 범위 위반."""

    retryable = False


class DriftInputError(PlatformError):
    """required_metric에 필요한 필드가 WindowStats에 없음."""

    retryable = False


# --- LLMClient / Judge ---
class LLMRateLimitError(PlatformError):
    """LLM 제공자 호출량 제한. HTTP 429."""

    retryable = True


class LLMTransientError(PlatformError):
    """5xx, 타임아웃, 연결 오류."""

    retryable = True


class LLMPermanentError(PlatformError):
    """400/401/403. 재시도해도 달라지지 않는 오류."""

    retryable = False


class BudgetExceededError(PlatformError):
    """지출 한도 초과. 2단계 채점만 중단하고 1단계는 유지한다."""

    retryable = False


class JudgeParseError(PlatformError):
    """채점 결과를 정해진 구조로 파싱하지 못함. 1회 재시도 후 최종 실패."""

    retryable = True


# --- CostCalculator ---
class PricingNotFoundError(PlatformError):
    """단가표에 모델이 없음. 0으로 대체하지 않는다."""

    retryable = False


# --- Notifier ---
class NotificationTransientError(PlatformError):
    """429·5xx·타임아웃."""

    retryable = True


class NotificationPermanentError(PlatformError):
    """400(페이로드 오류)·404(Webhook 폐기)."""

    retryable = False
