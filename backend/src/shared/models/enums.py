"""코드값 — docs/specs/erd.md > 8. 코드값 (Enum). DB는 VARCHAR + CHECK로 저장한다."""

from enum import StrEnum


class VersionKind(StrEnum):
    PROMPT = "prompt"
    MODEL = "model"
    RETRIEVAL = "retrieval"
    JUDGE_PROMPT = "judge_prompt"
    ROUTING = "routing"
    PRICING = "pricing"
    NOTIFICATION = "notification"  # 콘솔 알림 설정 — 원인 후보 제외 (policies.md > 3.3)


class ChangeSource(StrEnum):
    DEPLOY = "deploy"
    INJECTION = "injection"
    CONSOLE = "console"


class TraceStatus(StrEnum):
    OK = "OK"
    ERROR = "ERROR"


class SpanKind(StrEnum):
    RETRIEVAL = "RETRIEVAL"
    PROMPT = "PROMPT"
    LLM = "LLM"
    OTHER = "OTHER"


class EvalJobStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class EvalLabel(StrEnum):
    SUPPORTED = "SUPPORTED"
    HALLUCINATED = "HALLUCINATED"
    UNVERIFIABLE = "UNVERIFIABLE"


class RoutedReason(StrEnum):
    THRESHOLD = "threshold"
    SAMPLE = "sample"
    NONE = "none"


class QualityMetric(StrEnum):
    QUALITY_SCORE = "quality_score"
    HALLUCINATION_RATE = "hallucination_rate"
    EMBEDDING_DISTANCE = "embedding_distance"


class DetectorName(StrEnum):
    FIXED_THRESHOLD = "fixed_threshold"
    KS_TEST = "ks_test"
    EMBEDDING_DISTANCE = "embedding_distance"


class IncidentStatus(StrEnum):
    OPEN = "OPEN"
    INVESTIGATING = "INVESTIGATING"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


class McpTool(StrEnum):
    LIST_VERSION_CHANGES = "list_version_changes"
    GET_QUALITY_TIMESERIES = "get_quality_timeseries"
    COMPARE_VERSIONS = "compare_versions"
    SEARCH_TRACES = "search_traces"
    GET_JUDGE_FEEDBACK = "get_judge_feedback"


class NotificationChannel(StrEnum):
    SLACK = "slack"
    EMAIL = "email"


class NotificationStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"


class InjectionMode(StrEnum):
    EXPERIMENT = "experiment"
    DEMO = "demo"


class InjectionStatus(StrEnum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"


def check_in(column: str, enum: type[StrEnum]) -> str:
    """`column IN ('a','b')` CHECK 식."""
    values = ",".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"
