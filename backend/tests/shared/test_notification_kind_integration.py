"""알림 설정 kind 리비전 — `notification` 허용과 왕복 (PostgreSQL 필요, integration)."""

import hashlib

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from alembic import command
from src.shared.config import get_settings
from src.shared.db import create_engine
from tests.console.dbutil import BACKEND

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

INSERT = text(
    "INSERT INTO versions (kind, name, content_hash, config, created_at) "
    "VALUES (:kind, 'n', :hash, '{}', now())"
)


def _config() -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    return config


async def test_notification_kind_allowed_and_round_trip() -> None:
    get_settings.cache_clear()
    command.upgrade(_config(), "head")
    engine = create_engine(get_settings())
    digest = hashlib.sha256(b"kind-test").hexdigest()
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM versions WHERE content_hash = :h"), {"h": digest})
            await conn.execute(INSERT, {"kind": "notification", "hash": digest})
            await conn.execute(text("DELETE FROM versions WHERE content_hash = :h"), {"h": digest})
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(INSERT, {"kind": "alert", "hash": digest})
    finally:
        await engine.dispose()

    command.downgrade(_config(), "e65397e82191")
    command.upgrade(_config(), "head")
