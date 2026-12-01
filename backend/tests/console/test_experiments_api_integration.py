"""실험 지표 API — 로그인·결과 파일 조회 (PostgreSQL 필요, integration)."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from src.console.auth.service import AuthService
from src.console.main import create_app
from src.console.settings import SESSION_TTL
from tests.console.dbutil import SECRET, fresh_engine, login, seed_admin

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

URL = "/api/v1/experiments/judge-reliability"
RUN_ID = "20261201-judge-reliability-b1-s42"


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = await fresh_engine()
    await seed_admin(eng)
    yield eng
    await eng.dispose()


def _client(engine: AsyncEngine, results_dir: Path) -> httpx.AsyncClient:
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(secret_key=SECRET, ttl=SESSION_TTL),
        experiment_results_dir=results_dir,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="https://console")


async def test_requires_login(engine: AsyncEngine, tmp_path: Path) -> None:
    async with _client(engine, tmp_path) as client:
        assert (await client.get(URL)).status_code == 401


async def test_empty_then_file(engine: AsyncEngine, tmp_path: Path) -> None:
    async with _client(engine, tmp_path) as client:
        assert (await login(client)).status_code == 200
        empty = (await client.get(URL)).json()["data"]
        assert empty["sampleCount"] == 0 and empty["runId"] is None

        run_dir = tmp_path / "B" / RUN_ID
        run_dir.mkdir(parents=True)
        metrics = {
            "judgeKey": "claude-sonnet-5-5-judge-pairwise-v1",
            "sampleCount": 181,
            "agreementRate": 0.7766,
            "agreementRateWithTies": 0.6113,
            "cohensKappa": 0.3909,
            "humanAgreementRate": 0.6718,
            "positionBias": {"swapConsistency": 0.7624},
            "lengthBias": {"longerWinRate": 0.6768},
            "confusionMatrix": {"labels": ["A", "B", "tie"], "matrix": [[1, 0, 0]]},
            "disagreements": [],
        }
        (run_dir / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")

        res = await client.get(URL, params={"runId": RUN_ID})
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["runId"] == RUN_ID
        assert data["humanAgreementRate"] == 0.6718
