"""콘솔 통합 테스트 공용 — 마이그레이션 head 적용 후 빈 테이블로 시작한다."""

from pathlib import Path

import httpx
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


SECRET = "test-secret-key-" + "x" * 16  # 32자 — 테스트 전용 더미 키
USERNAME = "admin"
PASSWORD = "admin-password-01"  # 테스트 전용 더미 비밀번호


async def seed_admin(engine: AsyncEngine) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.console.auth.accounts import upsert_account
    from src.shared.db import utc_now

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s, s.begin():
        await upsert_account(
            s, username=USERNAME, password=PASSWORD, display_name="운영자", now=utc_now()
        )


def console_client(engine: AsyncEngine, **service_kwargs: object) -> httpx.AsyncClient:
    """세션 쿠키가 `Secure`이므로 https 기준 URL로 만든다."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.console.auth.service import AuthService
    from src.console.main import create_app
    from src.console.settings import SESSION_TTL

    kwargs: dict[str, object] = {"secret_key": SECRET, "ttl": SESSION_TTL, **service_kwargs}
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(**kwargs),  # type: ignore[arg-type]
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="https://console")


async def login(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/login", json={"username": USERNAME, "password": PASSWORD}
    )
