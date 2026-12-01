"""원인 분석 에이전트 설정 — 변수명·기본값은 docs/ops/env-setup.md > Agent.

도구는 `AGENT_DB_DSN`(읽기 전용 계정 `driftsight_ro`)으로만 DB를 본다(ADR-007). 에이전트 서비스는
쓰기 계정을 받지 않는다. 결과 저장은 Drift Monitor가 한다(api.md > 13).
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.shared.config import BaseAppSettings


class AgentSettings(BaseAppSettings):
    agent_db_dsn: SecretStr  # 읽기 전용 계정 DSN — 기본값 없이 필수
    agent_port: int = 8004
    # policies.md > 2.1 · 3.5 — 조사 1건 상한
    agent_max_calls: int = Field(default=12, ge=1)
    agent_max_tokens: int = Field(default=60_000, ge=1)
    # 에이전트는 채점과 같은 중형 모델을 쓴다(ADR-015, env-setup.md > LLM_JUDGE_MODEL)
    anthropic_api_key: SecretStr | None = None
    llm_judge_model: str = "claude-sonnet-5-5"
    llm_budget_usd: Decimal = Field(default=Decimal("200"), ge=0)
    configs_dir: Path = Path("configs")

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


@lru_cache(maxsize=1)
def get_agent_settings() -> AgentSettings:
    return AgentSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다


def read_only_sessionmaker(dsn: str) -> async_sessionmaker[AsyncSession]:
    """도구 전용 세션 팩토리. 커넥션 시간대는 UTC로 고정한다(shared.db와 같다)."""
    engine = create_async_engine(
        dsn, pool_pre_ping=True, connect_args={"server_settings": {"timezone": "UTC"}}
    )
    return async_sessionmaker(engine, expire_on_commit=False)
