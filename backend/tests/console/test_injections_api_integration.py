"""주입 실험 API — 실행·중복 차단(8.2-9)·RAG 실패·조회 (PostgreSQL 필요, integration)."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.console.auth.service import AuthService
from src.console.injections.service import InjectionDeps
from src.console.main import create_app
from src.console.settings import SESSION_TTL
from src.shared.models import InjectionEvent, InjectionRun
from tests.console.dbutil import SECRET, fresh_engine, login, seed_admin

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CONFIGS = Path(__file__).resolve().parents[3] / "configs"


class FakeStarter:
    def __init__(self, status: int = 202) -> None:
        self.status = status
        self.started: list[uuid.UUID] = []

    async def start(self, run_id: uuid.UUID) -> int:
        self.started.append(run_id)
        return self.status


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = await fresh_engine()
    async with eng.begin() as conn:
        await conn.execute(
            text("TRUNCATE injection_events, injection_runs RESTART IDENTITY CASCADE")
        )
    await seed_admin(eng)
    yield eng
    await eng.dispose()


@asynccontextmanager
async def _client(
    engine: AsyncEngine, starter: FakeStarter | None
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(secret_key=SECRET, ttl=SESSION_TTL),
        InjectionDeps(configs_dir=CONFIGS, starter=starter),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://console") as client:
        assert (await login(client)).status_code == 200
        yield client


def _key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


DEMO = {"scenarioId": "SCN-001", "mode": "demo", "immediate": True}


async def _runs(engine: AsyncEngine) -> list[InjectionRun]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        return list((await s.execute(select(InjectionRun))).scalars())


async def test_requires_login(engine: AsyncEngine) -> None:
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(secret_key=SECRET, ttl=SESSION_TTL),
        InjectionDeps(configs_dir=CONFIGS, starter=FakeStarter()),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://console") as c:
        assert (await c.post("/api/v1/injections", json=DEMO, headers=_key())).status_code == 401
        assert (await c.get("/api/v1/injections/scenarios")).status_code == 401


async def test_start_records_run_and_events_then_calls_rag(engine: AsyncEngine) -> None:
    starter = FakeStarter()
    async with _client(engine, starter) as c:
        res = await c.post("/api/v1/injections", json={**DEMO, "seed": 7}, headers=_key())

    assert res.status_code == 202
    data = res.json()["data"]
    assert data["status"] == "RUNNING" and data["mode"] == "demo"
    assert [e["plannedAt"] for e in data["plannedEvents"]] == [data["startedAt"]] * 3  # 즉시
    assert [str(r) for r in starter.started] == [data["runId"]]
    runs = await _runs(engine)
    assert len(runs) == 1 and runs[0].seed == 7 and len(runs[0].scenario_hash) == 64
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        events = list((await s.execute(select(InjectionEvent))).scalars())
    assert sorted(e.is_decoy for e in events) == [False, True, True]  # 정답 앞·뒤 디코이
    assert all(e.applied_at is None for e in events)


async def test_experiment_mode_uses_scenario_minutes(engine: AsyncEngine) -> None:
    async with _client(engine, FakeStarter()) as c:
        res = await c.post(
            "/api/v1/injections",
            json={"scenarioId": "SCN-001", "mode": "experiment"},
            headers=_key(),
        )
        bad = await c.post(
            "/api/v1/injections",
            json={"scenarioId": "SCN-001", "mode": "experiment", "immediate": True},
            headers=_key(),
        )

    assert res.status_code == 202
    planned = [e["plannedAt"] for e in res.json()["data"]["plannedEvents"]]
    assert planned[0] != planned[1]  # 20분·30분·31분
    assert bad.status_code == 400 and bad.json()["error"]["details"][0]["field"] == "immediate"


async def test_same_idempotency_key_returns_same_run(engine: AsyncEngine) -> None:
    starter = FakeStarter()
    key = _key()
    async with _client(engine, starter) as c:
        first = await c.post("/api/v1/injections", json=DEMO, headers=key)
        again = await c.post("/api/v1/injections", json=DEMO, headers=key)

    assert first.status_code == again.status_code == 202
    assert first.json()["data"]["runId"] == again.json()["data"]["runId"]
    assert len(starter.started) == 1 and len(await _runs(engine)) == 1


async def test_second_run_rejected_while_running(engine: AsyncEngine) -> None:
    async with _client(engine, FakeStarter()) as c:
        assert (await c.post("/api/v1/injections", json=DEMO, headers=_key())).status_code == 202
        res = await c.post("/api/v1/injections", json=DEMO, headers=_key())

    assert res.status_code == 409
    assert res.json()["error"]["code"] == "INJECTION_ALREADY_RUNNING"


async def test_concurrent_requests_start_only_one_run(engine: AsyncEngine) -> None:
    starter = FakeStarter()
    async with _client(engine, starter) as c:
        results = await asyncio.gather(
            *(c.post("/api/v1/injections", json=DEMO, headers=_key()) for _ in range(4))
        )

    assert sorted(r.status_code for r in results) == [202, 409, 409, 409]
    assert len(await _runs(engine)) == 1 and len(starter.started) == 1


@pytest.mark.parametrize(
    ("rag_status", "code"),
    [
        (503, "INJECTION_UNAVAILABLE"),
        (0, "INJECTION_UNAVAILABLE"),
        (409, "INJECTION_ALREADY_RUNNING"),
    ],
)
async def test_rag_failure_aborts_run(engine: AsyncEngine, rag_status: int, code: str) -> None:
    async with _client(engine, FakeStarter(rag_status)) as c:
        res = await c.post("/api/v1/injections", json=DEMO, headers=_key())

    assert res.json()["error"]["code"] == code
    runs = await _runs(engine)
    assert len(runs) == 1 and runs[0].status == "ABORTED"  # 다음 실행을 막지 않는다


async def test_request_validation(engine: AsyncEngine) -> None:
    async with _client(engine, FakeStarter()) as c:
        no_key = await c.post("/api/v1/injections", json=DEMO)
        unknown = await c.post(
            "/api/v1/injections", json={**DEMO, "scenarioId": "SCN-999"}, headers=_key()
        )
        bad_mode = await c.post("/api/v1/injections", json={**DEMO, "mode": "x"}, headers=_key())

    assert no_key.status_code == 400
    assert no_key.json()["error"]["details"][0]["field"] == "Idempotency-Key"
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "SCENARIO_NOT_FOUND"
    assert bad_mode.status_code == 400


async def test_list_detail_and_scenarios(engine: AsyncEngine) -> None:
    async with _client(engine, FakeStarter()) as c:
        run_id = (await c.post("/api/v1/injections", json=DEMO, headers=_key())).json()["data"][
            "runId"
        ]
        listing = await c.get("/api/v1/injections", params={"scenarioId": "SCN-001"})
        empty = await c.get("/api/v1/injections", params={"status": "COMPLETED"})
        detail = await c.get(f"/api/v1/injections/{run_id}")
        missing = await c.get(f"/api/v1/injections/{uuid.uuid4()}")
        scenarios = await c.get("/api/v1/injections/scenarios")

    page = listing.json()["data"]
    assert page["totalElements"] == 1 and page["content"][0]["runId"] == run_id
    assert empty.json()["data"]["totalElements"] == 0
    d = detail.json()["data"]
    assert d["baseline"] == {
        "prompt": "rag-qa-v1",
        "model": "rag-gen-v1",
        "topK": 4,
        "chunkSize": 200,
    }
    assert d["traffic"]["durationMin"] == 90
    assert [e["isDecoy"] for e in d["events"]] == [True, False, True]
    assert all(e["appliedAt"] is None and e["changeId"] is None for e in d["events"])
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "INJECTION_RUN_NOT_FOUND"
    assert [s["scenarioId"] for s in scenarios.json()["data"]] == [
        "SCN-000",
        "SCN-001",
        "SCN-003",
        "SCN-005",
    ]
