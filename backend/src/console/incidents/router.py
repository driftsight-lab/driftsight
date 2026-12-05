"""인시던트 API — api.md > 5.2 목록 · 5.3 상세 · 5.4 상태 변경."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.console.deps import CurrentOperator, DbSession
from src.console.incidents import service
from src.console.params import RequiredRange
from src.console.responses import MAX_PAGE_SIZE, ok
from src.shared.db import utc_now
from src.shared.models.enums import IncidentStatus, QualityMetric

router = APIRouter(prefix="/api/v1/incidents")


class DismissRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["DISMISSED"]
    note: str | None = Field(default=None, max_length=500)


@router.get("")
async def list_incidents(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    status: Annotated[list[IncidentStatus] | None, Query()] = None,
    metric: QualityMetric | None = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> JSONResponse:
    return ok(
        await service.list_incidents(
            session,
            window,
            statuses=[s.value for s in status or []],
            metric=metric.value if metric else None,
            page=page,
            size=size,
        )
    )


@router.get("/{incident_id}")
async def get_incident(
    _: CurrentOperator, session: DbSession, incident_id: uuid.UUID
) -> JSONResponse:
    return ok(await service.get_incident(session, incident_id, utc_now()))


@router.patch("/{incident_id}")
async def dismiss_incident(
    operator: CurrentOperator, session: DbSession, incident_id: uuid.UUID, body: DismissRequest
) -> JSONResponse:
    return ok(
        await service.dismiss(
            session, incident_id, note=body.note, actor=operator.username, at=utc_now()
        )
    )
