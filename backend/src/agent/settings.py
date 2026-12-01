"""원인 분석 에이전트 설정 — 변수명·기본값은 docs/ops/env-setup.md > Agent.

도구는 `AGENT_DB_DSN`(읽기 전용 계정 `aisv_ro`)으로만 DB를 본다(ADR-007).
"""

from functools import lru_cache

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.shared.config import BaseAppSettings


class AgentSettings(BaseAppSettings):
    agent_db_dsn: SecretStr  # 읽기 전용 계정 DSN — 기본값 없이 필수


@lru_cache(maxsize=1)
def get_agent_settings() -> AgentSettings:
    return AgentSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다


def read_only_sessionmaker(dsn: str) -> async_sessionmaker[AsyncSession]:
    """도구 전용 세션 팩토리. 커넥션 시간대는 UTC로 고정한다(shared.db와 같다)."""
    engine = create_async_engine(
        dsn, pool_pre_ping=True, connect_args={"server_settings": {"timezone": "UTC"}}
    )
    return async_sessionmaker(engine, expire_on_commit=False)
