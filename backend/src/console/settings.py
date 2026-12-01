"""콘솔 설정 — 변수명·기본값은 docs/ops/env-setup.md > Console.

시간·횟수 정책 값은 환경 변수로 열지 않는다. 정책 문서의 값을 상수로 둔다.
"""

from datetime import timedelta
from functools import lru_cache

from pydantic import Field, SecretStr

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

# api.md > 0.1 — 조회 기간 최대 90일
MAX_RANGE = timedelta(days=90)


class ConsoleSettings(BaseAppSettings):
    # 세션 토큰 HMAC 키 — 비밀값, 기본값 없음(env-setup.md > Console)
    console_secret_key: SecretStr = Field(min_length=32)
    otel_service_name: str = "console"


@lru_cache(maxsize=1)
def get_console_settings() -> ConsoleSettings:
    return ConsoleSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다
