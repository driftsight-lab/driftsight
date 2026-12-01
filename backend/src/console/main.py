"""관제 콘솔 API (:8002) — api.md > 0. 공통 규약.

- 모든 응답에 `X-Request-Id`를 붙인다. 500 응답의 서버 로그와 대조하는 수단이다(api.md > 0.1).
- 응답 형식은 `{success, message, data}` / `{success, error{code, message, details}}`.
- CORS를 설정하지 않는다 — 콘솔과 API가 같은 출처다(ADR-018).
"""

import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.console.errors import install_error_handlers
from src.shared.db import get_sessionmaker

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-Id"


def create_app(session_factory: async_sessionmaker[AsyncSession] | None = None) -> FastAPI:
    app = FastAPI(title="aisv-console", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.session_factory = session_factory
    install_error_handlers(app)

    @app.middleware("http")
    async def request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = uuid.uuid4().hex
        request.state.request_id = rid
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = rid
        return response

    def factory() -> async_sessionmaker[AsyncSession]:
        return app.state.session_factory or get_sessionmaker()

    @app.get("/health")
    async def health() -> JSONResponse:
        db = "UP"
        try:
            async with factory()() as session:
                await session.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001 — 헬스체크는 상태만 보고한다
            logger.warning("health db check failed: %s", type(exc).__name__)
            db = "DOWN"
        return JSONResponse({"status": "UP" if db == "UP" else "DEGRADED", "db": db})

    return app


app = create_app()
