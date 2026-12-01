"""MCP 조회 전용 도구 5종 — api.md > 11. MCP 도구 · ADR-007.

- DB는 읽기 전용 계정(`driftsight_ro`) 세션으로만 본다. 쓰기는 DB 권한이 거부한다(8.2-10).
- 조회·응답 조립은 Console API와 같은 함수를 쓴다. 에이전트가 사람이 볼 수 없는
  데이터로 결론을 내지 않게 하기 위해서다(api.md > 11.1).
- 조회 기간은 조사 범위 안으로 자른다. 반환은 32KB 상한이며 넘으면 목록 뒤쪽을 뺀다.
- 오류는 예외로 올리지 않고 `{"error": "..."}`로 돌려준다(api.md > 11.3).
"""

import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agent.scope import InvestigationScope
from src.console.errors import ApiError
from src.console.metrics import repository as metrics_repo
from src.console.metrics.service import point_body
from src.console.params import TimeRange, iso
from src.console.traces import repository as traces_repo
from src.console.traces.service import detail_body, list_item
from src.console.versions import compare as versions_compare
from src.console.versions import repository as versions_repo
from src.console.versions.service import list_changes
from src.shared.models.enums import DetectorName, EvalLabel, McpTool, QualityMetric, VersionKind

logger = logging.getLogger(__name__)

MAX_RESULT_BYTES = 32 * 1024  # api.md > 11.3 결과 크기
BODY_CHARS = 300  # api.md > 11.3 본문 길이
DEFAULT_SEARCH_LIMIT = 10
TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
_LIST_KEYS = ("changes", "points", "traces", "evaluations")


class ToolError(Exception):
    """도구가 `{"error": ...}`로 돌려줄 사유."""


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ListVersionChangesArgs(_Args):
    start: datetime = Field(alias="from")
    end: datetime = Field(alias="to")
    kind: VersionKind | None = None


class QualityTimeseriesArgs(_Args):
    metric: QualityMetric
    start: datetime = Field(alias="from")
    end: datetime = Field(alias="to")
    detector_name: DetectorName | None = Field(default=None, alias="detectorName")


class CompareVersionsArgs(_Args):
    kind: str
    version_id_a: int = Field(alias="versionIdA")
    version_id_b: int = Field(alias="versionIdB")
    start: datetime | None = Field(default=None, alias="from")
    end: datetime | None = Field(default=None, alias="to")


class SearchTracesArgs(_Args):
    start: datetime = Field(alias="from")
    end: datetime = Field(alias="to")
    version_id: int | None = Field(default=None, alias="versionId")
    min_score: float | None = Field(default=None, ge=0, le=1, alias="minScore")
    label: EvalLabel | None = None
    limit: int = Field(default=DEFAULT_SEARCH_LIMIT, ge=1, le=20)


class JudgeFeedbackArgs(_Args):
    trace_id: str = Field(alias="traceId")


def _scope_body(window: TimeRange) -> dict[str, str | None]:
    return {"from": iso(window.start), "to": iso(window.end)}


def fit(result: dict[str, Any], limit: int = MAX_RESULT_BYTES) -> dict[str, Any]:
    """직렬화 크기가 상한을 넘으면 목록 뒤쪽 원소부터 빼고 `truncated: true`를 붙인다."""

    def size(value: dict[str, Any]) -> int:
        return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))

    if size(result) <= limit:
        return result
    key = next((k for k in _LIST_KEYS if isinstance(result.get(k), list)), None)
    if key is None:
        return {"error": "result exceeds 32KB"}
    items = list(result[key])
    trimmed = {**result, key: items, "truncated": True}
    while items and size(trimmed) > limit:
        items.pop()
    if size(trimmed) > limit:
        return {"error": "result exceeds 32KB"}
    return trimmed


class ReadOnlyTools:
    """조사 1건의 도구 실행기. 세션은 호출마다 열고 커밋하지 않는다."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        scope: InvestigationScope,
        *,
        window_size_sec: int,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._scope = scope
        self._window_size = window_size_sec
        self._handlers: dict[
            str, tuple[type[_Args], Callable[[AsyncSession, Any], Awaitable[dict[str, Any]]]]
        ] = {
            McpTool.LIST_VERSION_CHANGES: (ListVersionChangesArgs, self._list_version_changes),
            McpTool.GET_QUALITY_TIMESERIES: (QualityTimeseriesArgs, self._quality_timeseries),
            McpTool.COMPARE_VERSIONS: (CompareVersionsArgs, self._compare_versions),
            McpTool.SEARCH_TRACES: (SearchTracesArgs, self._search_traces),
            McpTool.GET_JUDGE_FEEDBACK: (JudgeFeedbackArgs, self._judge_feedback),
        }

    async def call(self, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
        entry = self._handlers.get(name)
        if entry is None:
            return {"error": f"unknown tool {name!r}"}
        model, handler = entry
        try:
            parsed = model.model_validate(args or {})
        except ValidationError as exc:
            fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in exc.errors())
            return {"error": f"invalid arguments: {fields}"}
        try:
            async with self._sessionmaker() as session:
                return fit(await handler(session, parsed))
        except ToolError as exc:
            return {"error": str(exc)}
        except ApiError as exc:
            return {"error": exc.code}
        except SQLAlchemyError as exc:
            logger.warning("tool %s failed: %s", name, type(exc).__name__)
            return {"error": f"database error: {type(exc).__name__}"}

    def _window(self, start: datetime, end: datetime) -> TimeRange:
        window = self._scope.clamp(start, end)
        if window is None:
            raise ToolError(
                "requested period is outside the investigation scope "
                f"{iso(self._scope.start)} ~ {iso(self._scope.end)}"
            )
        return window

    async def _list_version_changes(
        self, session: AsyncSession, a: ListVersionChangesArgs
    ) -> dict[str, Any]:
        window = self._window(a.start, a.end)
        kind = a.kind.value if a.kind else None
        return {
            "scope": _scope_body(window),
            "changes": await list_changes(session, window, kind, None),
        }

    async def _quality_timeseries(
        self, session: AsyncSession, a: QualityTimeseriesArgs
    ) -> dict[str, Any]:
        window = self._window(a.start, a.end)
        detector = a.detector_name.value if a.detector_name else self._scope.detector_name
        rows = await metrics_repo.windows(
            session,
            window,
            metric=a.metric.value,
            detector_name=detector,
            window_size_sec=self._window_size,
        )
        return {
            "scope": _scope_body(window),
            "metric": a.metric.value,
            "detectorName": detector,
            "windowSizeSec": self._window_size,
            "points": [point_body(r, a.metric.value) for r in rows],
        }

    async def _compare_versions(
        self, session: AsyncSession, a: CompareVersionsArgs
    ) -> dict[str, Any]:
        if (a.start is None) != (a.end is None):
            raise ToolError("from and to must be given together")
        window = (
            self._scope.window if a.start is None or a.end is None else self._window(a.start, a.end)
        )
        body = await versions_compare.compare_versions(
            session, a.kind, a.version_id_a, a.version_id_b, window
        )
        return {"scope": _scope_body(window), **body}

    async def _search_traces(self, session: AsyncSession, a: SearchTracesArgs) -> dict[str, Any]:
        window = self._window(a.start, a.end)
        by_kind: dict[str, int] = {}
        if a.version_id is not None:
            version = await versions_repo.get_version(session, a.version_id)
            if version is None or version.kind not in versions_compare.VERSION_COLUMNS:
                raise ToolError("versionId must be a prompt, model or retrieval version")
            by_kind[version.kind] = a.version_id
        f = traces_repo.TraceFilter(
            window=window,
            prompt_version_id=by_kind.get("prompt"),
            model_version_id=by_kind.get("model"),
            retrieval_version_id=by_kind.get("retrieval"),
            min_score=a.min_score,
            label=a.label.value if a.label else None,
        )
        rows, total = await traces_repo.list_traces(
            session,
            f,
            page=0,
            size=a.limit,
            sort_field="startedAt",
            descending=True,
            preview_chars=BODY_CHARS,
        )
        return {
            "scope": _scope_body(window),
            "totalElements": total,
            "traces": [list_item(r) for r in rows],
        }

    async def _judge_feedback(self, session: AsyncSession, a: JudgeFeedbackArgs) -> dict[str, Any]:
        if not TRACE_ID.fullmatch(a.trace_id):
            raise ToolError("traceId must be 32 lowercase hex characters")
        detail = await traces_repo.get_trace(session, a.trace_id)
        if detail is None:
            raise ToolError("trace not found")
        if not self._scope.contains(detail.trace.started_at):
            raise ToolError("trace is outside the investigation scope")
        body = detail_body(detail)
        answer = detail.trace.answer
        return {
            "traceId": detail.trace.trace_id,
            "startedAt": iso(detail.trace.started_at),
            "questionPreview": detail.trace.question[:BODY_CHARS],
            "answerPreview": answer[:BODY_CHARS] if answer is not None else None,
            "evaluations": body["evaluations"],
        }
