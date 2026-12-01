"""로그인·세션 API (PostgreSQL 필요) — api.md > 1장, test-plan 8.2-12 · 8.4-1."""

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.console.auth.accounts import disable_account
from src.shared.db import utc_now
from src.shared.models import UserSession
from tests.console.dbutil import (
    PASSWORD,
    USERNAME,
    console_client,
    fresh_engine,
    login,
    seed_admin,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = await fresh_engine()
    await seed_admin(engine)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def client(engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    async with console_client(engine) as c:
        yield c


async def test_login_sets_secure_cookie_and_stores_hash_only(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    resp = await login(client)

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["username"] == USERNAME
    assert data["displayName"] == "운영자"
    assert data["expiresAt"].endswith("Z")
    cookie = resp.headers["set-cookie"]
    for attr in ("session=", "HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=86400"):
        assert attr.lower() in cookie.lower()
    token = re.search(r"session=([^;]+)", cookie).group(1)  # type: ignore[union-attr]

    factory = async_sessionmaker(engine)
    async with factory() as s:
        stored = (await s.execute(select(UserSession.token_hash))).scalar_one()
    assert token not in stored and len(stored) == 64

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["data"]["username"] == USERNAME


async def test_wrong_password_and_unknown_user_look_the_same(client: httpx.AsyncClient) -> None:
    wrong = await client.post(
        "/api/v1/auth/login", json={"username": USERNAME, "password": "x" * 12}
    )
    unknown = await client.post(
        "/api/v1/auth/login", json={"username": "nobody", "password": PASSWORD}
    )

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert "set-cookie" not in wrong.headers


async def test_short_password_is_invalid_request(client: httpx.AsyncClient) -> None:
    resp = await client.post("/api/v1/auth/login", json={"username": USERNAME, "password": "x"})

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_REQUEST"


async def test_five_failures_lock_for_ten_minutes(client: httpx.AsyncClient) -> None:
    bad = {"username": USERNAME, "password": "y" * 12}
    codes = [(await client.post("/api/v1/auth/login", json=bad)).status_code for _ in range(5)]
    locked = await login(client)  # 올바른 비밀번호도 잠금 중에는 거부

    assert codes == [401] * 5
    assert locked.status_code == 429
    assert locked.json()["error"]["code"] == "LOGIN_ATTEMPTS_EXCEEDED"
    assert locked.headers["Retry-After"] == "600"


async def test_logout_revokes_session(client: httpx.AsyncClient) -> None:
    issued = await login(client)
    token = re.search(r"session=([^;]+)", issued.headers["set-cookie"]).group(1)  # type: ignore[union-attr]

    out = await client.post("/api/v1/auth/logout")
    client.cookies.clear()
    after = await client.get("/api/v1/auth/me", headers={"Cookie": f"session={token}"})

    assert out.status_code == 200
    assert "max-age=0" in out.headers["set-cookie"].lower()
    assert after.json()["error"]["code"] == "SESSION_REVOKED"


async def test_expired_session(engine: AsyncEngine) -> None:
    """8.2-12 A — TTL을 짧게 두고 시계를 지나가게 한다."""
    clock = {"now": datetime(2026, 12, 1, tzinfo=UTC)}
    async with console_client(engine, ttl=timedelta(seconds=1), now=lambda: clock["now"]) as client:
        await login(client)
        clock["now"] += timedelta(seconds=2)
        resp = await client.get("/api/v1/auth/me")

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "SESSION_EXPIRED"


async def test_disabled_account_session_revoked(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    """8.2-12 B — 비활성화 직후 기존 세션은 `SESSION_REVOKED`, 재로그인도 불가."""
    await login(client)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s, s.begin():
        await disable_account(s, username=USERNAME, now=utc_now())

    resp = await client.get("/api/v1/auth/me")
    relogin = await login(client)

    assert resp.json()["error"]["code"] == "SESSION_REVOKED"
    assert relogin.status_code == 401


async def test_unknown_cookie_is_unauthorized(client: httpx.AsyncClient) -> None:
    client.cookies.set("session", "forged-token", domain="console")
    resp = await client.get("/api/v1/auth/me")

    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


async def test_every_console_route_requires_login(client: httpx.AsyncClient) -> None:
    """8.4-1 — `/health`와 `POST /auth/login`을 뺀 모든 경로가 쿠키 없이 401."""
    app = client._transport.app  # type: ignore[attr-defined]
    public = {("GET", "/health"), ("POST", "/api/v1/auth/login")}
    checked = 0
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if (method.upper(), path) in public or not path.startswith("/api/"):
                continue
            url = re.sub(r"\{[^}]+\}", "0" * 32, path)
            resp = await client.request(method.upper(), url)
            assert resp.status_code == 401, (method, path)
            assert resp.json()["error"]["code"] == "UNAUTHORIZED"
            checked += 1
    assert checked >= 2


async def test_query_rate_limit(client: httpx.AsyncClient) -> None:
    await login(client)
    app = client._transport.app  # type: ignore[attr-defined]
    app.state.query_limiter.limit = 2

    codes = [(await client.get("/api/v1/auth/me")).status_code for _ in range(3)]

    assert codes == [200, 200, 429]
