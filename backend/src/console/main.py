"""관제 콘솔 API (:8002) — api.md > 0. 공통 규약.

- 모든 응답에 `X-Request-Id`를 붙인다. 500 응답의 서버 로그와 대조하는 수단이다(api.md > 0.1).
- 응답 형식은 `{success, message, data}` / `{success, error{code, message, details}}`.
- CORS를 설정하지 않는다 — 콘솔과 API가 같은 출처다(ADR-018).
"""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.console.auth.router import router as auth_router
from src.console.auth.service import AuthService
from src.console.errors import install_error_handlers
from src.console.experiments.router import router as experiments_router
from src.console.incidents.router import router as incidents_router
from src.console.injections.rag_client import RagRunStarter
from src.console.injections.router import router as injections_router
from src.console.injections.service import InjectionDeps
from src.console.metrics.router import router as metrics_router
from src.console.notifications.router import router as notifications_router
from src.console.notifications.service import NotificationDeps
from src.console.ratelimit import LoginLockout, SlidingWindowLimiter
from src.console.routing.router import router as routing_router
from src.console.settings import (
    LOGIN_LOCK_SECONDS,
    LOGIN_MAX_FAILURES,
    PREVIEW_LIMIT_PER_MINUTE,
    QUERY_LIMIT_PER_MINUTE,
    QUERY_LIMIT_WINDOW_SECONDS,
    SESSION_TTL,
    ConsoleSettings,
    get_console_settings,
)
from src.console.traces.router import router as traces_router
from src.console.versions.router import router as versions_router
from src.shared.db import get_sessionmaker

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-Id"


def _injection_deps(settings: ConsoleSettings) -> InjectionDeps:
    token = settings.rag_internal_token
    starter = RagRunStarter(settings.rag_internal_url, token.get_secret_value()) if token else None
    return InjectionDeps(configs_dir=settings.configs_dir.resolve(), starter=starter)


def _notification_deps(settings: ConsoleSettings) -> NotificationDeps:
    return NotificationDeps(
        default_cooldown_minutes=settings.drift_notify_cooldown_minutes,
        console_public_url=settings.console_public_url,
        webhook_configured=settings.slack_webhook_url_quality is not None,
    )


def create_app(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    auth_service: AuthService | None = None,
    injection: InjectionDeps | None = None,
    experiment_results_dir: Path | None = None,
    routing_defaults: tuple[float, float] | None = None,
    notification: NotificationDeps | None = None,
) -> FastAPI:
    """테스트는 세션 팩토리와 `AuthService`(키·TTL·시계)를 주입한다.

    주입하지 않으면 기동(lifespan) 시 환경 변수에서 만든다.
    `CONSOLE_SECRET_KEY`가 없거나 32자 미만이면 기동하지 않는다.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.auth_service is None:
            settings = get_console_settings()
            app.state.auth_service = AuthService(
                secret_key=settings.console_secret_key.get_secret_value(), ttl=SESSION_TTL
            )
        if app.state.injection is None:
            app.state.injection = _injection_deps(get_console_settings())
        if app.state.experiment_results_dir is None:
            app.state.experiment_results_dir = get_console_settings().experiment_results_dir
        if app.state.routing_defaults is None:
            settings = get_console_settings()
            app.state.routing_defaults = (
                settings.worker_onnx_threshold,
                settings.worker_sample_rate,
            )
        if app.state.notification is None:
            app.state.notification = _notification_deps(get_console_settings())
        yield

    app = FastAPI(
        title="driftsight-console",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.session_factory = session_factory
    app.state.auth_service = auth_service
    app.state.injection = injection
    app.state.experiment_results_dir = experiment_results_dir
    app.state.routing_defaults = routing_defaults
    app.state.notification = notification
    app.state.preview_limiter = SlidingWindowLimiter(
        PREVIEW_LIMIT_PER_MINUTE, QUERY_LIMIT_WINDOW_SECONDS
    )
    app.state.login_lockout = LoginLockout(LOGIN_MAX_FAILURES, LOGIN_LOCK_SECONDS)
    app.state.query_limiter = SlidingWindowLimiter(
        QUERY_LIMIT_PER_MINUTE, QUERY_LIMIT_WINDOW_SECONDS
    )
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

    app.state.factory = factory
    app.include_router(auth_router)
    app.include_router(metrics_router)
    app.include_router(traces_router)
    app.include_router(versions_router)
    app.include_router(injections_router)
    app.include_router(incidents_router)
    app.include_router(experiments_router)
    app.include_router(routing_router)
    app.include_router(notifications_router)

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
