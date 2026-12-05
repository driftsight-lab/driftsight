"""버전 목록·변경 이력 API (PostgreSQL 필요) — api.md 4.2 · 4.3."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.shared.models import VersionChange
from tests.console.dbutil import add_version, console_client, fresh_engine, login, seed_admin

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
RANGE = {"from": "2026-12-01T09:00:00Z", "to": "2026-12-01T10:00:00Z"}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    engine: AsyncEngine = await fresh_engine()
    await seed_admin(engine)
    async with async_sessionmaker(engine)() as s, s.begin():
        v1 = await add_version(s, "prompt", "rag-qa-v1")
        v2 = await add_version(s, "prompt", "rag-qa-v2")
        m1 = await add_version(s, "model", "haiku")
        s.add(
            VersionChange(
                kind="prompt",
                from_version_id=None,
                to_version_id=v1,
                source="deploy",
                changed_at=T0,
            )
        )
        s.add(
            VersionChange(
                kind="model",
                from_version_id=None,
                to_version_id=m1,
                source="deploy",
                changed_at=T0 + timedelta(minutes=1),
            )
        )
        s.add(
            VersionChange(
                kind="prompt",
                from_version_id=v1,
                to_version_id=v2,
                source="injection",
                actor="SCN-001",
                changed_at=T0 + timedelta(minutes=30),
            )
        )
        s.add(
            VersionChange(
                kind="prompt",
                from_version_id=v2,
                to_version_id=v1,
                source="console",
                changed_at=T0 + timedelta(hours=2),
            )
        )  # 기간 밖
    async with console_client(engine) as c:
        await login(c)
        yield c
    await engine.dispose()


async def test_versions_by_kind_latest_first(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/versions", params={"kind": "prompt", "size": 1})

    data = resp.json()["data"]
    assert data["totalElements"] == 2 and data["hasNext"] is True
    item = data["content"][0]
    assert item["name"] == "rag-qa-v2"
    assert item["config"] == {"name": "rag-qa-v2"}
    assert item["configTruncated"] is False
    assert len(item["contentHash"]) == 64


async def test_version_changes_latest_first_with_filters(client: httpx.AsyncClient) -> None:
    all_ = (await client.get("/api/v1/version-changes", params=RANGE)).json()["data"]
    prompt = (
        await client.get("/api/v1/version-changes", params={**RANGE, "kind": "prompt"})
    ).json()["data"]
    injected = (
        await client.get("/api/v1/version-changes", params={**RANGE, "source": "injection"})
    ).json()["data"]

    assert [c["kind"] for c in all_] == ["prompt", "model", "prompt"]
    assert all_[0]["fromVersion"]["name"] == "rag-qa-v1"
    assert all_[0]["toVersion"]["name"] == "rag-qa-v2"
    assert all_[0]["actor"] == "SCN-001"
    assert all_[-1]["fromVersion"] is None
    assert len(prompt) == 2 and len(injected) == 1


async def test_invalid_kind(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/versions", params={"kind": "unknown"})

    assert resp.json()["error"]["code"] == "INVALID_REQUEST"
