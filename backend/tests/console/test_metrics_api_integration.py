"""대시보드 API 요청·응답 (PostgreSQL 필요) — api.md 2.2~2.4, 0.5 기간 검증."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from tests.console.dbutil import add_trace, console_client, fresh_engine, login, seed_admin

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
RANGE = {"from": "2026-12-01T09:00:00Z", "to": "2026-12-01T11:00:00Z"}
REVERSED = {"from": "2026-12-02T00:00:00Z", "to": RANGE["to"]}
TOO_LONG = {"from": "2026-01-01T00:00:00Z", "to": RANGE["to"]}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    engine: AsyncEngine = await fresh_engine()
    await seed_admin(engine)
    async with async_sessionmaker(engine)() as s, s.begin():
        await add_trace(s, started_at=T0, stage1=("0.2", "SUPPORTED"))
        await add_trace(
            s,
            started_at=T0 + timedelta(minutes=1),
            stage1=("0.8", "HALLUCINATED"),
            stage2=("0.3", "HALLUCINATED", "0.01"),
        )
    async with console_client(engine) as c:
        await login(c)
        yield c
    await engine.dispose()


async def test_summary_api(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/metrics/summary", params=RANGE)

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert set(data) == {
        "traceCount",
        "avgQualityScore",
        "hallucinationRate",
        "totalCostUsd",
        "generationCostUsd",
        "evaluationCostUsd",
        "p95LatencyMs",
        "stage2Ratio",
    }
    assert data["traceCount"] == 2
    assert data["avgQualityScore"] == pytest.approx(0.55)
    assert data["hallucinationRate"] == 0.5


async def test_timeseries_api_defaults(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/metrics/timeseries", params=RANGE)

    assert resp.status_code == 200
    assert resp.json()["data"] == {"points": [], "annotations": []}


async def test_cost_api(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/metrics/cost", params={**RANGE, "groupBy": "hour"})

    data = resp.json()["data"]
    assert data["items"][0]["key"] == "2026-12-01T09:00:00Z"
    assert data["projectedFullJudgeCostUsd"] == 0.02
    assert data["savingRate"] == 0.5


@pytest.mark.parametrize(
    ("path", "params", "code"),
    [
        (
            "/api/v1/metrics/summary",
            {"from": "2026-12-02T00:00:00Z", "to": RANGE["to"]},
            "INVALID_TIME_RANGE",
        ),
        (
            "/api/v1/metrics/summary",
            {"from": "2026-01-01T00:00:00Z", "to": RANGE["to"]},
            "INVALID_TIME_RANGE",
        ),
        ("/api/v1/metrics/summary", {"to": RANGE["to"]}, "INVALID_REQUEST"),
        ("/api/v1/metrics/timeseries", {**RANGE, "metric": "latency"}, "INVALID_REQUEST"),
        ("/api/v1/metrics/cost", {**RANGE, "groupBy": "day"}, "INVALID_REQUEST"),
    ],
)
async def test_invalid_params(
    client: httpx.AsyncClient, path: str, params: dict[str, str], code: str
) -> None:
    resp = await client.get(path, params=params)

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == code
