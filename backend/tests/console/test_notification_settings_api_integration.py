"""알림 설정 API — 저장 이력·검증·미리보기·한도 (PostgreSQL 필요, integration)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.console.auth.service import AuthService
from src.console.main import create_app
from src.console.notifications.service import NotificationDeps
from src.console.settings import SESSION_TTL
from src.shared.models import Incident, VersionChange
from tests.console.dbutil import SECRET, fresh_engine, login, seed_admin
from tests.drift.factory import add_incident, add_window

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

URL = "/api/v1/notification-settings"
DEPS = NotificationDeps(
    default_cooldown_minutes=30,
    console_public_url="https://console.example",
    webhook_configured=False,
)
BODY = {"channel": "slack", "enabled": False, "scoreThreshold": 0.85, "cooldownMinutes": 60}


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = await fresh_engine()
    async with eng.begin() as conn:
        await conn.execute(text("TRUNCATE notifications, agent_steps, incidents CASCADE"))
    await seed_admin(eng)
    yield eng
    await eng.dispose()


def _client(engine: AsyncEngine) -> httpx.AsyncClient:
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(secret_key=SECRET, ttl=SESSION_TTL),
        routing_defaults=(0.6, 0.05),
        notification=DEPS,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="https://console")


async def _changes(engine: AsyncEngine) -> list[tuple[str, str, str | None]]:
    async with async_sessionmaker(engine)() as s:
        rows = await s.execute(
            select(VersionChange.kind, VersionChange.source, VersionChange.actor)
        )
        return [tuple(r) for r in rows]


async def test_requires_login(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        assert (await client.get(URL)).status_code == 401
        assert (await client.post(f"{URL}/preview")).status_code == 401


async def test_save_records_notification_kind_once(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        await login(client)
        before = (await client.get(URL)).json()["data"]
        assert before["enabled"] is True and before["cooldownMinutes"] == 30
        assert before["versionId"] is None and before["webhookConfigured"] is False

        saved = (await client.put(URL, json=BODY)).json()["data"]
        assert saved["enabled"] is False and saved["cooldownMinutes"] == 60
        assert saved["costThresholdUsd"] is None and saved["changedBy"] == "admin"
        again = (await client.put(URL, json=BODY)).json()["data"]
        assert again["versionId"] == saved["versionId"]

        # 라우팅 정책 원본(kind=routing)과 섞이지 않는다
        routing = (await client.get("/api/v1/routing-policy")).json()["data"]
        assert routing["source"] == "default"
    assert await _changes(engine) == [("notification", "console", "admin")]


@pytest.mark.parametrize(
    "body",
    [
        {**BODY, "cooldownMinutes": 4},
        {**BODY, "cooldownMinutes": 1441},
        {**BODY, "channel": "email"},
        {**BODY, "scoreThreshold": 1.2},
        {**BODY, "costThresholdUsd": -1},
    ],
)
async def test_invalid_settings_rejected(engine: AsyncEngine, body: dict) -> None:
    async with _client(engine) as client:
        await login(client)
        res = await client.put(URL, json=body)
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "INVALID_NOTIFICATION_SETTINGS"
    assert await _changes(engine) == []


async def test_preview_example_then_latest_incident(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        await login(client)
        example = (await client.post(f"{URL}/preview")).json()["data"]
        assert example["sample"] is True
        assert "원인 후보 1순위" in example["rendered"]

        factory = async_sessionmaker(engine, expire_on_commit=False)
        detected = datetime(2026, 12, 1, 9, 5, tzinfo=UTC)
        async with factory() as s, s.begin():
            window = await add_window(
                s, datetime(2026, 12, 1, 9, 0, tzinfo=UTC), is_drift=True, drift_score=-0.2
            )
            incident_id = await add_incident(s, window, detected)
            await s.execute(
                update(Incident)
                .where(Incident.id == incident_id)
                .values(agent_result={"candidates": [{"label": "prompt: a → b", "evidence": "e"}]})
            )
        real = (await client.post(f"{URL}/preview")).json()["data"]
    assert real["sample"] is False
    assert real["causeCandidate"] == "prompt: a → b"
    assert real["consoleUrl"] == f"https://console.example/incidents?id={incident_id}"
    assert real["rendered"].startswith(f"*{real['title']}*")


async def test_preview_rate_limited(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        await login(client)
        codes = [(await client.post(f"{URL}/preview")).status_code for _ in range(21)]
    assert codes[:20] == [200] * 20
    assert codes[20] == 429
