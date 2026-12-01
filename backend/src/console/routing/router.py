"""라우팅 정책 API — api.md > 6.1.1 현재 정책 · 6.2 시뮬레이션 · 6.3 적용."""

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.console.deps import CurrentOperator, DbSession
from src.console.errors import ApiError
from src.console.params import RequiredRange
from src.console.responses import ok
from src.console.routing import service
from src.shared.db import utc_now

router = APIRouter(prefix="/api/v1/routing-policy")

MAX_GRID_AXIS = 10


class ApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: float
    sample_rate: float = Field(alias="sampleRate")
    note: str | None = Field(default=None, max_length=500)


def _defaults(request: Request) -> tuple[float, float]:
    """변경 이력이 없을 때의 초기값 (τ, r) — 워커와 같은 환경 변수(policies.md > 3.2)."""
    defaults: tuple[float, float] = request.app.state.routing_defaults
    return defaults


def _axis(raw: str) -> list[float]:
    try:
        values = [float(v) for v in raw.split(",") if v.strip()]
    except ValueError as exc:
        raise ApiError("INVALID_ROUTING_POLICY") from exc
    if not values or len(values) > MAX_GRID_AXIS:
        raise ApiError("INVALID_ROUTING_POLICY")
    return [service.check_value(v) for v in values]


@router.get("")
async def get_policy(_: CurrentOperator, session: DbSession, request: Request) -> JSONResponse:
    return ok(await service.current_policy(session, *_defaults(request)))


@router.get("/simulation")
async def get_simulation(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    thresholds: Annotated[str, Query(max_length=200)] = "0.3,0.5,0.7",
    sample_rates: Annotated[str, Query(alias="sampleRates", max_length=200)] = "0,0.05,0.1",
) -> JSONResponse:
    grid = await service.simulation(session, window, _axis(thresholds), _axis(sample_rates))
    return ok(grid)


@router.put("")
async def put_policy(
    operator: CurrentOperator, session: DbSession, request: Request, body: ApplyRequest
) -> JSONResponse:
    threshold, sample_rate = _defaults(request)
    return ok(
        await service.apply_policy(
            session,
            body.threshold,
            body.sample_rate,
            actor=operator.username,
            note=body.note,
            now=utc_now(),
            default_threshold=threshold,
            default_sample_rate=sample_rate,
        )
    )
