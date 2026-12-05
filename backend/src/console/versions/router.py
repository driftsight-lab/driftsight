"""버전 API — api.md > 4.2 버전 목록 · 4.3 변경 이력 · 4.4 버전 비교."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from src.console.deps import CurrentOperator, DbSession
from src.console.params import RequiredRange
from src.console.responses import MAX_PAGE_SIZE, ok
from src.console.versions import service
from src.console.versions.compare import compare_versions, compare_window
from src.shared.models.enums import ChangeSource, VersionKind

router = APIRouter(prefix="/api/v1")


@router.get("/versions")
async def list_versions(
    _: CurrentOperator,
    session: DbSession,
    kind: VersionKind,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> JSONResponse:
    return ok(await service.list_versions(session, kind.value, page=page, size=size))


@router.get("/version-changes")
async def list_changes(
    _: CurrentOperator,
    session: DbSession,
    window: RequiredRange,
    kind: VersionKind | None = None,
    source: ChangeSource | None = None,
) -> JSONResponse:
    return ok(
        await service.list_changes(
            session, window, kind.value if kind else None, source.value if source else None
        )
    )


@router.get("/versions/compare")
async def compare(
    _: CurrentOperator,
    session: DbSession,
    kind: VersionKind,
    version_id_a: Annotated[int, Query(alias="versionIdA", ge=1)],
    version_id_b: Annotated[int, Query(alias="versionIdB", ge=1)],
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
) -> JSONResponse:
    window = compare_window(start, end)
    return ok(await compare_versions(session, kind.value, version_id_a, version_id_b, window))
