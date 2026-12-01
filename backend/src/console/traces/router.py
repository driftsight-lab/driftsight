"""트레이스 API — api.md > 3.2 목록 · 3.3 상세."""

from typing import Annotated

from fastapi import APIRouter, Path, Query
from fastapi.responses import JSONResponse

from src.console.deps import CurrentOperator, DbSession
from src.console.params import RequiredRange, parse_sort
from src.console.responses import MAX_PAGE_SIZE, ok
from src.console.traces import service
from src.console.traces.repository import SORT_COLUMNS, TraceFilter
from src.shared.models.enums import EvalLabel, RoutedReason

router = APIRouter(prefix="/api/v1/traces")


@router.get("")
async def list_traces(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    prompt_version_id: Annotated[int | None, Query(alias="promptVersionId", ge=1)] = None,
    retrieval_version_id: Annotated[int | None, Query(alias="retrievalVersionId", ge=1)] = None,
    min_score: Annotated[float | None, Query(alias="minScore", ge=0.0, le=1.0)] = None,
    max_score: Annotated[float | None, Query(alias="maxScore", ge=0.0, le=1.0)] = None,
    routed_reason: Annotated[RoutedReason | None, Query(alias="routedReason")] = None,
    label: EvalLabel | None = None,
    keyword: Annotated[str | None, Query(min_length=2, max_length=200)] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    sort: str | None = None,
) -> JSONResponse:
    sort_field, descending = parse_sort(sort, SORT_COLUMNS, "startedAt")
    f = TraceFilter(
        window=window,
        prompt_version_id=prompt_version_id,
        retrieval_version_id=retrieval_version_id,
        min_score=min_score,
        max_score=max_score,
        routed_reason=routed_reason.value if routed_reason else None,
        label=label.value if label else None,
        keyword=keyword,
    )
    return ok(
        await service.list_traces(
            session, f, page=page, size=size, sort_field=sort_field, descending=descending
        )
    )


@router.get("/{trace_id}")
async def get_trace(
    _: CurrentOperator,
    session: DbSession,
    trace_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
) -> JSONResponse:
    return ok(await service.get_trace(session, trace_id))
