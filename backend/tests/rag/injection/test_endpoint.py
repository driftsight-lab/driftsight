"""내부 회차 시작 엔드포인트 — 토큰·상태 코드 (DB 없이 가짜 실행기)."""

import uuid
from typing import Any

import httpx
import pytest

from src.rag.injection.runner import RunnerBusyError, RunNotStartableError
from src.rag.main import InjectionGate, create_app
from tests.rag.injection.helpers import fake_runtime

pytestmark = pytest.mark.asyncio

TOKEN = "t" * 32


class FakeRunner:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.started: list[uuid.UUID] = []

    async def start(self, run_id: uuid.UUID) -> None:
        if self.error is not None:
            raise self.error
        self.started.append(run_id)

    async def shutdown(self) -> None:
        return None


async def _post(gate: InjectionGate | None, headers: dict[str, str]) -> httpx.Response:
    app = create_app(fake_runtime(None), gate)
    run_id = "6f1c1d2e-0000-4000-8000-000000000001"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://rag") as http:
            return await http.post(f"/internal/v1/injections/{run_id}", headers=headers)


def _gate(runner: Any) -> InjectionGate:
    return InjectionGate(TOKEN, runner)


async def test_disabled_without_token_setting() -> None:
    res = await _post(None, {"X-Internal-Token": TOKEN})
    assert res.status_code == 404


async def test_wrong_or_missing_token_rejected() -> None:
    runner = FakeRunner()
    assert (await _post(_gate(runner), {})).status_code == 401
    assert (await _post(_gate(runner), {"X-Internal-Token": "x"})).status_code == 401
    assert runner.started == []


async def test_valid_token_starts_run() -> None:
    runner = FakeRunner()
    res = await _post(_gate(runner), {"X-Internal-Token": TOKEN})

    assert res.status_code == 202 and res.json()["status"] == "RUNNING"
    assert [str(r) for r in runner.started] == [res.json()["runId"]]


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (RunnerBusyError("x"), 409, "INJECTION_ALREADY_RUNNING"),
        (RunNotStartableError("x"), 404, "INJECTION_RUN_NOT_FOUND"),
        (FileNotFoundError("q"), 503, "INJECTION_UNAVAILABLE"),
    ],
)
async def test_start_errors_map_to_codes(error: Exception, status: int, code: str) -> None:
    res = await _post(_gate(FakeRunner(error)), {"X-Internal-Token": TOKEN})
    assert res.status_code == status and res.json() == {"error": code}
