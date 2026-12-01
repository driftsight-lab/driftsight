"""주입 실험 API — api.md > 9.1 · 9.1-1 · 9.1-2 · 9.2 · 9.3."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.console.deps import CurrentOperator, DbSession
from src.console.errors import ApiError
from src.console.injections import service
from src.console.injections.repository import RunFilter
from src.console.injections.service import InjectionDeps
from src.console.responses import MAX_PAGE_SIZE, ok, page
from src.shared.db import utc_now
from src.shared.models.enums import InjectionMode, InjectionStatus

router = APIRouter(prefix="/api/v1/injections")


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenarioId: str = Field(pattern=r"^SCN-\d{3}$")  # noqa: N815 — 요청 바디는 camelCase
    mode: InjectionMode
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    immediate: bool = False


def _deps(request: Request) -> InjectionDeps:
    deps: InjectionDeps = request.app.state.injection
    return deps


def _idempotency_key(value: str | None) -> str:
    try:
        if value is None or uuid.UUID(value).version != 4:
            raise ValueError(value)
    except ValueError as exc:
        details = [{"field": "Idempotency-Key", "reason": "UUID v4가 필요합니다."}]
        raise ApiError("INVALID_REQUEST", details=details) from exc
    return value.lower()


@router.get("/scenarios")
async def list_scenarios(_: CurrentOperator, request: Request) -> JSONResponse:
    return ok(service.list_scenarios(_deps(request)))


@router.post("")
async def start_injection(
    operator: CurrentOperator,
    request: Request,
    body: StartRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    key = _idempotency_key(idempotency_key)
    deps = _deps(request)
    user = str(operator.user_id)
    cached = deps.idempotency.get(user, key)
    if cached is not None:
        return ok(cached[1], message="주입 실험을 시작했습니다.", status=cached[0])
    data = await service.start_run(
        request.app.state.factory(),
        deps,
        scenario_id=body.scenarioId,
        mode=body.mode,
        seed=body.seed,
        immediate=body.immediate,
        now=utc_now(),
    )
    deps.idempotency.put(user, key, 202, data)
    return ok(data, message="주입 실험을 시작했습니다.", status=202)


@router.get("")
async def list_runs(
    _: CurrentOperator,
    session: DbSession,
    scenario_id: Annotated[str | None, Query(alias="scenarioId", pattern=r"^SCN-\d{3}$")] = None,
    mode: InjectionMode | None = None,
    status: InjectionStatus | None = None,
    page_no: Annotated[int, Query(alias="page", ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> JSONResponse:
    f = RunFilter(
        scenario_id=scenario_id,
        mode=mode.value if mode else None,
        status=status.value if status else None,
    )
    content, total = await service.list_runs(session, f, page=page_no, size=size)
    return ok(page(content, page=page_no, size=size, total=total))


@router.get("/{run_id}")
async def get_run(_: CurrentOperator, session: DbSession, run_id: uuid.UUID) -> JSONResponse:
    return ok(await service.get_run(session, run_id))
