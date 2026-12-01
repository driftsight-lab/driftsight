"""트레이스 API 요청·응답 (PostgreSQL 필요) — api.md 3.2 · 3.3."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from tests.console.dbutil import add_trace, console_client, fresh_engine, login, seed_admin

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
RANGE = {"from": "2026-12-01T09:00:00Z", "to": "2026-12-01T10:00:00Z"}
TID = "b" * 32


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    engine: AsyncEngine = await fresh_engine()
    await seed_admin(engine)
    async with async_sessionmaker(engine)() as s, s.begin():
        await add_trace(s, started_at=T0, trace_id=TID, stage1=("0.7", "HALLUCINATED"))
    async with console_client(engine) as c:
        await login(c)
        yield c
    await engine.dispose()


async def test_list_api(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/traces", params={**RANGE, "sort": "latencyMs,asc"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["totalElements"] == 1
    assert set(data["content"][0]) == {
        "traceId",
        "startedAt",
        "questionPreview",
        "answerPreview",
        "stage1Score",
        "stage2Score",
        "label",
        "routedReason",
        "costUsd",
        "latencyMs",
        "versions",
    }


async def test_detail_api(client: httpx.AsyncClient) -> None:
    resp = await client.get(f"/api/v1/traces/{TID}")

    assert resp.status_code == 200
    assert resp.json()["data"]["traceId"] == TID


@pytest.mark.parametrize(
    ("url", "params", "status", "code"),
    [
        (f"/api/v1/traces/{'c' * 32}", {}, 404, "TRACE_NOT_FOUND"),
        ("/api/v1/traces/NOT-HEX", {}, 400, "INVALID_REQUEST"),
        ("/api/v1/traces", {**RANGE, "keyword": "a"}, 400, "INVALID_REQUEST"),
        ("/api/v1/traces", {**RANGE, "size": "101"}, 400, "INVALID_REQUEST"),
        ("/api/v1/traces", {**RANGE, "sort": "question,asc"}, 400, "INVALID_REQUEST"),
        ("/api/v1/traces", {**RANGE, "minScore": "1.5"}, 400, "INVALID_REQUEST"),
        ("/api/v1/traces", {**RANGE, "routedReason": "manual"}, 400, "INVALID_REQUEST"),
    ],
)
async def test_errors(
    client: httpx.AsyncClient, url: str, params: dict[str, str], status: int, code: str
) -> None:
    resp = await client.get(url, params=params)

    assert resp.status_code == status
    assert resp.json()["error"]["code"] == code
