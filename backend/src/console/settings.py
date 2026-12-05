"""콘솔 설정 — 변수명·기본값은 docs/ops/env-setup.md > Console.

시간·횟수 정책 값은 환경 변수로 열지 않는다. 정책 문서의 값을 상수로 둔다.
"""

from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator

from src.shared.config import BaseAppSettings

# policies.md > 1.2 · 2.1 — 세션 토큰 TTL 24시간, 연장 없음
SESSION_TTL = timedelta(hours=24)
SESSION_COOKIE = "session"

# policies.md > 1.1 · api.md > 0.8 — 아이디+IP 5회 실패 시 10분 잠금
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 600

# api.md > 0.8 — 조회 API 사용자당 300회/분
QUERY_LIMIT_PER_MINUTE = 300
QUERY_LIMIT_WINDOW_SECONDS = 60

# api.md > 0.8 — 알림 미리보기 사용자당 20회/분
PREVIEW_LIMIT_PER_MINUTE = 20

# api.md > 0.1 — 조회 기간 최대 90일
MAX_RANGE = timedelta(days=90)


class ConsoleSettings(BaseAppSettings):
    # 세션 토큰 HMAC 키 — 비밀값, 기본값 없음(env-setup.md > Console)
    console_secret_key: SecretStr = Field(min_length=32)
    otel_service_name: str = "console"
    # 주입 실험 (api.md > 9·12.3) — 시나리오는 configs/scenarios/, 실행은 RAG 내부 엔드포인트
    configs_dir: Path = Path("configs")
    rag_internal_url: str = "http://rag:8000"
    rag_internal_token: SecretStr | None = None
    # 실험 지표 (api.md > 8.2) — 실험 결과 파일 디렉터리 (protocol.md > 0.3)
    experiment_results_dir: Path = Path("docs/experiments/results")
    # 라우팅 정책 초기값 (api.md > 6.1.1) — 워커와 같은 변수, 변경 이력이 없을 때만 쓴다
    worker_onnx_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    worker_sample_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    # 알림 설정 (api.md > 7) — 미리보기 링크 기준 주소, Webhook은 설정 여부만 응답한다
    console_public_url: str = "http://localhost:3000"
    slack_webhook_url_quality: SecretStr | None = None

    @field_validator("rag_internal_token", "slack_webhook_url_quality", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        """`.env.example`의 빈 값은 미설정 — 주입 실행을 열지 않는다."""
        return None if isinstance(value, str) and not value.strip() else value


@lru_cache(maxsize=1)
def get_console_settings() -> ConsoleSettings:
    return ConsoleSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다
