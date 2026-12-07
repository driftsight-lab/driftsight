"""라우팅 정책 API — 적용 이력(8.2-6)·워커 반영·시뮬레이션 (PostgreSQL 필요, integration)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.console.auth.service import AuthService
from src.console.main import create_app
from src.console.settings import SESSION_TTL
from src.shared.models import VersionChange
from src.worker.router import ThresholdSampleRouter
from src.worker.routing import RoutingPolicy, RoutingStep
from tests.console.dbutil import SECRET, add_trace, fresh_engine, login, seed_admin

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

URL = "/api/v1/routing-policy"
T0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = await fresh_engine()
    await seed_admin(eng)
    yield eng
    await eng.dispose()


def _client(engine: AsyncEngine) -> httpx.AsyncClient:
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(secret_key=SECRET, ttl=SESSION_TTL),
        routing_defaults=(0.6, 0.05),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="https://console")


async def _routing_changes(engine: AsyncEngine) -> list[VersionChange]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        rows = await s.execute(select(VersionChange).where(VersionChange.kind == "routing"))
        return list(rows.scalars())


async def test_requires_login(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        assert (await client.get(URL)).status_code == 401
        put = await client.put(URL, json={"threshold": 0.5, "sampleRate": 0.05})
        assert put.status_code == 401


async def test_apply_records_once_and_worker_reads_it(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        assert (await login(client)).status_code == 200
        before = (await client.get(URL)).json()["data"]
        assert before == {
            "threshold": 0.6,
            "sampleRate": 0.05,
            "versionId": None,
            "source": "default",
            "changedAt": None,
            "changedBy": None,
        }

        body = {"threshold": 0.5, "sampleRate": 0.05, "note": "격자 결과 반영"}
        first = await client.put(URL, json=body)
        assert first.status_code == 200
        applied = first.json()["data"]
        assert applied["threshold"] == 0.5 and applied["source"] == "console"
        assert applied["changedBy"] == "admin"

        # 8.2-6 — 같은 값 재적용은 이력을 만들지 않는다
        again = (await client.put(URL, json=body)).json()["data"]
        assert again["versionId"] == applied["versionId"]
        assert again["changedAt"] == applied["changedAt"]

        changes = await _routing_changes(engine)
        assert [(c.source, c.actor, c.from_version_id) for c in changes] == [
            ("console", "admin", None)
        ]

        # 되돌림은 새 이력 1건
        await client.put(URL, json={"threshold": 0.7, "sampleRate": 0.1})
        await client.put(URL, json=body)
        assert len(await _routing_changes(engine)) == 3
        assert (await client.get(URL)).json()["data"]["threshold"] == 0.5

    # 워커는 다음 배치에서 콘솔 정책을 읽는다(policies.md > 3.2)
    step = RoutingStep(ThresholdSampleRouter(), RoutingPolicy(0.6, 0.05))
    async with async_sessionmaker(engine)() as s:
        policy = await step.current_policy(s)
    assert (policy.threshold, policy.sample_rate) == (0.5, 0.05)


async def test_invalid_values_rejected(engine: AsyncEngine) -> None:
    async with _client(engine) as client:
        await login(client)
        for body in ({"threshold": 1.5, "sampleRate": 0.05}, {"threshold": 0.5, "sampleRate": -1}):
            res = await client.put(URL, json=body)
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "INVALID_ROUTING_POLICY"
        assert (await client.put(URL, json={"threshold": 0.5})).status_code == 400
    assert await _routing_changes(engine) == []


async def test_simulation(engine: AsyncEngine) -> None:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s, s.begin():
        await add_trace(
            s, started_at=T0, stage1=("0.9", "HALLUCINATED"), stage2=("0.2", "HALLUCINATED", "0.01")
        )
        sampled = await add_trace(
            s,
            started_at=T0 + timedelta(minutes=1),
            stage1=("0.2", "SUPPORTED"),
            stage2=("0.3", "HALLUCINATED", "0.03"),
        )
        await add_trace(s, started_at=T0 + timedelta(minutes=2), stage1=("0.1", "SUPPORTED"))
        await s.execute(
            text("UPDATE evaluations SET routed_reason = 'sample' WHERE trace_pk = :pk"),
            {"pk": sampled},
        )
        count = await s.scalar(select(func.count()).select_from(VersionChange))
        assert count == 0

    params = {
        "from": T0.isoformat(),
        "to": (T0 + timedelta(hours=1)).isoformat(),
        "thresholds": "0.5",
        "sampleRates": "0,0.5",
    }
    async with _client(engine) as client:
        await login(client)
        res = await client.get(f"{URL}/simulation", params=params)
        assert res.status_code == 200
        data = res.json()["data"]
    assert data["baseline"] == {"fullJudgeCostUsd": pytest.approx(0.06)}
    assert data["traceCount"] == 3
    r0, r_half = data["grid"]
    assert r0["stage2Count"] == 1.0 and r0["missRate"] == pytest.approx(0.6667)
    assert r_half["stage2Count"] == 2.0 and r_half["savingRate"] == pytest.approx(0.3333)
