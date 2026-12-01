"""버전 비교 (PostgreSQL 필요) — api.md 4.4 모집단·오류."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.shared.models import Trace
from tests.console.dbutil import (
    add_trace,
    add_version,
    console_client,
    fresh_engine,
    login,
    seed_admin,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
IDS: dict[str, int] = {}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    engine: AsyncEngine = await fresh_engine()
    await seed_admin(engine)
    async with async_sessionmaker(engine)() as s, s.begin():
        IDS["a"] = await add_version(s, "prompt", "rag-qa-v1")
        IDS["b"] = await add_version(s, "prompt", "rag-qa-v2")
        IDS["m"] = await add_version(s, "model", "haiku")
        IDS["r"] = await add_version(s, "retrieval", "bm25-v1")
        for i in range(35):
            for key, s1, label in (("a", "0.1", "SUPPORTED"), ("b", "0.8", "HALLUCINATED")):
                pk = await add_trace(
                    s,
                    started_at=T0 + timedelta(seconds=i),
                    prompt_version_id=IDS[key],
                    stage1=(s1, label),
                )
                await s.execute(
                    update(Trace)
                    .where(Trace.id == pk)
                    .values(model_version_id=IDS["m"], retrieval_version_id=IDS["r"])
                )
        # 버전 3종이 다 연결되지 않은 트레이스는 모집단에서 빠진다
        await add_trace(
            s, started_at=T0, prompt_version_id=IDS["a"], stage1=("0.9", "HALLUCINATED")
        )
    async with console_client(engine) as c:
        await login(c)
        yield c
    await engine.dispose()


async def test_compare_population_and_significance(client: httpx.AsyncClient) -> None:
    resp = await client.get(
        "/api/v1/versions/compare",
        params={"kind": "prompt", "versionIdA": IDS["a"], "versionIdB": IDS["b"]},
    )

    data = resp.json()["data"]
    assert data["a"]["versionName"] == "rag-qa-v1"
    assert data["a"]["sampleCount"] == 35 and data["b"]["sampleCount"] == 35
    assert data["a"]["meanScore"] == 0.9 and data["b"]["meanScore"] == pytest.approx(0.2)
    assert data["a"]["hallucinationRate"] == 0.0 and data["b"]["hallucinationRate"] == 1.0
    assert data["significance"]["isSignificant"] is True


async def test_compare_with_window(client: httpx.AsyncClient) -> None:
    resp = await client.get(
        "/api/v1/versions/compare",
        params={
            "kind": "prompt",
            "versionIdA": IDS["a"],
            "versionIdB": IDS["b"],
            "from": "2026-12-01T09:00:00Z",
            "to": "2026-12-01T09:00:10Z",
        },
    )

    data = resp.json()["data"]
    assert data["a"]["sampleCount"] == 10
    assert data["significance"]["pValue"] is None


@pytest.mark.parametrize(
    ("params", "status", "code"),
    [
        ({"kind": "model", "versionIdA": "a", "versionIdB": "b"}, 404, "VERSION_NOT_FOUND"),
        ({"kind": "prompt", "versionIdA": "a", "versionIdB": 9999}, 404, "VERSION_NOT_FOUND"),
        ({"kind": "routing", "versionIdA": "a", "versionIdB": "b"}, 400, "INVALID_REQUEST"),
        ({"kind": "prompt", "versionIdA": "a"}, 400, "INVALID_REQUEST"),
    ],
)
async def test_compare_errors(
    client: httpx.AsyncClient, params: dict[str, object], status: int, code: str
) -> None:
    resolved = {k: IDS[v] if isinstance(v, str) and v in IDS else v for k, v in params.items()}
    resp = await client.get("/api/v1/versions/compare", params=resolved)  # type: ignore[arg-type]

    assert resp.status_code == status
    assert resp.json()["error"]["code"] == code
