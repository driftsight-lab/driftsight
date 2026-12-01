"""시드 계정·비활성화 (PostgreSQL 필요) — test-plan 8.4-4 · 8.2-12 B."""

import argparse
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.console import seed
from src.console.auth import repository
from src.console.auth.accounts import SeedResult, disable_account, upsert_account
from src.shared.db import utc_now
from src.shared.models import User, UserSession
from tests.console.dbutil import fresh_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = await fresh_engine()
    yield engine
    await engine.dispose()


async def _open_session(factory: async_sessionmaker, username: str, token: str) -> None:  # type: ignore[type-arg]
    async with factory() as s, s.begin():
        user = await repository.find_user(s, username)
        assert user is not None
        now = utc_now()
        await repository.insert_session(
            s,
            user_id=user.id,
            token_hash=token * 64,
            user_agent=None,
            expires_at=now + timedelta(hours=24),
            now=now,
        )


async def test_upsert_creates_then_unchanged_then_password_change_revokes(
    engine: AsyncEngine,
) -> None:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    kwargs = {"username": "admin", "display_name": "운영자"}

    async with factory() as s, s.begin():
        created = await upsert_account(s, password="first-password-1", now=utc_now(), **kwargs)
    await _open_session(factory, "admin", "a")
    async with factory() as s, s.begin():
        same = await upsert_account(s, password="first-password-1", now=utc_now(), **kwargs)
    async with factory() as s, s.begin():
        changed = await upsert_account(s, password="second-password-2", now=utc_now(), **kwargs)

    assert (created, same, changed) == (
        SeedResult.CREATED,
        SeedResult.UNCHANGED,
        SeedResult.PASSWORD_CHANGED,
    )
    async with factory() as s:
        stored = (await s.execute(select(User.password_hash))).scalar_one()
        revoked = (await s.execute(select(UserSession.revoked_at))).scalar_one()
    assert stored.startswith("$argon2id$")  # 8.4-4
    assert revoked is not None


async def test_disable_revokes_all_sessions_in_same_transaction(engine: AsyncEngine) -> None:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s, s.begin():
        await upsert_account(
            s, username="admin", password="first-password-1", display_name=None, now=utc_now()
        )
    await _open_session(factory, "admin", "a")
    await _open_session(factory, "admin", "b")

    # 폐기 도중 실패하면 비활성화도 남지 않는다(같은 트랜잭션)
    with pytest.raises(RuntimeError):
        async with factory() as s, s.begin():
            await disable_account(s, username="admin", now=utc_now())
            raise RuntimeError("abort")
    async with factory() as s:
        assert (await s.execute(select(User.disabled_at))).scalar_one() is None

    async with factory() as s, s.begin():
        revoked = await disable_account(s, username="admin", now=utc_now())

    assert revoked == 2
    async with factory() as s:
        assert (await s.execute(select(User.disabled_at))).scalar_one() is not None
        open_count = await s.execute(text("SELECT count(*) FROM sessions WHERE revoked_at IS NULL"))
        assert open_count.scalar_one() == 0


async def test_seed_cli_reads_env(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONSOLE_ADMIN_USERNAME", "operator")
    monkeypatch.setenv("CONSOLE_ADMIN_PASSWORD", "seed-password-01")

    created = await seed.run(argparse.Namespace(disable=None), seed.SeedSettings())  # type: ignore[call-arg]
    disabled = await seed.run(argparse.Namespace(disable="operator"), seed.SeedSettings())  # type: ignore[call-arg]

    assert created == "operator: created"
    assert disabled.startswith("disabled operator")


async def test_seed_cli_requires_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONSOLE_ADMIN_PASSWORD", raising=False)
    with pytest.raises(ValueError):
        await seed.run(argparse.Namespace(disable=None), seed.SeedSettings())  # type: ignore[call-arg]
