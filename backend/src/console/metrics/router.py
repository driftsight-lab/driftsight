"""대시보드 API — api.md > 2.2 요약 · 2.3 시계열 · 2.4 비용."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from src.console.deps import CurrentOperator, DbSession
from src.console.metrics import service
from src.console.params import RequiredRange
from src.console.responses import ok
from src.shared.models.enums import DetectorName, QualityMetric

router = APIRouter(prefix="/api/v1/metrics")


@router.get("/summary")
async def summary(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    prompt_version_id: Annotated[int | None, Query(alias="promptVersionId", ge=1)] = None,
) -> JSONResponse:
    return ok(await service.get_summary(session, window, prompt_version_id))


@router.get("/timeseries")
async def timeseries(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    metric: QualityMetric = QualityMetric.QUALITY_SCORE,
    detector_name: Annotated[DetectorName, Query(alias="detectorName")] = (
        DetectorName.FIXED_THRESHOLD
    ),
    window_size_sec: Annotated[int, Query(alias="windowSizeSec", gt=0)] = 300,
) -> JSONResponse:
    return ok(
        await service.get_timeseries(
            session,
            window,
            metric=metric.value,
            detector_name=detector_name.value,
            window_size_sec=window_size_sec,
        )
    )


@router.get("/cost")
async def cost(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    group_by: Annotated[Literal["version", "hour"], Query(alias="groupBy")] = "version",
) -> JSONResponse:
    return ok(await service.get_cost(session, window, group_by))
