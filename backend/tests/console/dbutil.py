"""콘솔 통합 테스트 공용 — 마이그레이션 head 적용 후 빈 테이블로 시작한다."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from src.shared.config import get_settings
from src.shared.db import create_engine

BACKEND = Path(__file__).resolve().parents[2]

# 콘솔이 읽는 테이블 전부 — FK 순서와 무관하게 CASCADE로 비운다
TABLES = (
    "sessions, users, evaluations, embeddings, eval_jobs, spans, quality_windows, "
    "version_changes, traces, versions"
)


async def fresh_engine() -> AsyncEngine:
    get_settings.cache_clear()
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")
    engine = create_engine(get_settings())
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    return engine
