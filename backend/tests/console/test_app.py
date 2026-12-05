"""콘솔 API 골격 — 응답·에러 형식, 요청 ID, 내부 정보 미노출(test-plan 8.4-3)."""

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import Query

from src.console.errors import ApiError
from src.console.main import create_app
from src.console.responses import ok, page


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()

    @app.get("/api/v1/_probe")
    async def probe(n: int = Query(ge=1)) -> object:
        if n == 1:
            raise ApiError("TRACE_NOT_FOUND")
        if n == 2:
            raise RuntimeError("SELECT question FROM traces -- secret path /app/src")
        return ok(page([n], page=0, size=20, total=1))

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://console") as c:
        yield c


@pytest.mark.asyncio
async def test_success_envelope_and_request_id(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/_probe", params={"n": 5})

    assert resp.status_code == 200
    assert resp.json() == {
        "success": True,
        "message": None,
        "data": {"content": [5], "page": 0, "size": 20, "totalElements": 1, "hasNext": False},
    }
    assert len(resp.headers["X-Request-Id"]) == 32


@pytest.mark.asyncio
async def test_api_error_format(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/_probe", params={"n": 1})

    assert resp.status_code == 404
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "TRACE_NOT_FOUND"
    assert body["error"]["details"] == []


@pytest.mark.asyncio
async def test_validation_error_has_field_without_input(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/_probe", params={"n": "-3"})

    assert resp.status_code == 400
    error = resp.json()["error"]
    assert error["code"] == "INVALID_REQUEST"
    assert error["details"][0]["field"] == "n"
    assert "-3" not in resp.text


@pytest.mark.asyncio
async def test_unknown_path_is_not_found(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/nope")

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_internal_error_hides_details(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/_probe", params={"n": 2})

    assert resp.status_code == 500
    assert resp.json()["error"]["code"] == "INTERNAL_ERROR"
    for leaked in ("SELECT", "traces", "/app/src", "RuntimeError"):
        assert leaked not in resp.text
    assert resp.headers["X-Request-Id"]


def test_page_has_next() -> None:
    assert page([1], page=0, size=1, total=2)["hasNext"] is True
    assert page([1], page=1, size=1, total=2)["hasNext"] is False


def test_unknown_error_code_rejected() -> None:
    with pytest.raises(ValueError):
        ApiError("NO_SUCH_CODE")
