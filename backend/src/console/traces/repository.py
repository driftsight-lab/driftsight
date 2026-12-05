"""트레이스 조회 쿼리 — api.md > 3.2 목록 · 3.3 상세.

목록은 단계별 최신 평가 1건 기준으로 거르고 정렬한다(2.2 비고와 같은 정의).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import TimeRange
from src.shared.models import Evaluation, Span, Trace, Version

PREVIEW_CHARS = 120  # api.md > 3.2 — 질문·응답 앞 120자

# 정렬 화이트리스트 — 사용자 입력을 SQL에 그대로 넣지 않는다
SORT_COLUMNS = {"startedAt": "started_at", "costUsd": "cost_usd", "latencyMs": "latency_ms"}


@dataclass(frozen=True)
class TraceFilter:
    window: TimeRange
    prompt_version_id: int | None = None
    model_version_id: int | None = None
    retrieval_version_id: int | None = None
    min_score: float | None = None
    max_score: float | None = None
    routed_reason: str | None = None
    label: str | None = None
    keyword: str | None = None


@dataclass(frozen=True)
class TraceListRow:
    trace_id: str
    started_at: datetime
    question_preview: str
    answer_preview: str | None
    stage1_score: Decimal | None
    stage2_score: Decimal | None
    label: str | None
    routed_reason: str
    cost_usd: Decimal
    latency_ms: int
    prompt_name: str | None
    model_name: str | None
    retrieval_name: str | None


def escape_like(keyword: str) -> str:
    """`%`·`_`·`\\`를 문자 그대로 찾도록 이스케이프한다(api.md > 3.2 비고)."""
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_LIST = """
WITH t AS (
    SELECT id, trace_id, started_at, question, answer, cost_usd, latency_ms,
           prompt_version_id, model_version_id, retrieval_version_id
    FROM traces
    WHERE started_at >= :start AND started_at < :end
      AND (CAST(:prompt_version_id AS BIGINT) IS NULL
           OR prompt_version_id = CAST(:prompt_version_id AS BIGINT))
      AND (CAST(:model_version_id AS BIGINT) IS NULL
           OR model_version_id = CAST(:model_version_id AS BIGINT))
      AND (CAST(:retrieval_version_id AS BIGINT) IS NULL
           OR retrieval_version_id = CAST(:retrieval_version_id AS BIGINT))
      AND (CAST(:keyword AS TEXT) IS NULL
           OR question ILIKE CAST(:keyword AS TEXT) ESCAPE '\\'
           OR answer ILIKE CAST(:keyword AS TEXT) ESCAPE '\\')
),
s1 AS (
    SELECT DISTINCT ON (trace_pk) trace_pk, score, label, routed_reason
    FROM evaluations
    WHERE stage = 1 AND trace_pk IN (SELECT id FROM t)
    ORDER BY trace_pk, created_at DESC, id DESC
),
s2 AS (
    SELECT DISTINCT ON (trace_pk) trace_pk, score, label
    FROM evaluations
    WHERE stage = 2 AND trace_pk IN (SELECT id FROM t)
    ORDER BY trace_pk, created_at DESC, id DESC
),
rows AS (
    SELECT t.trace_id, t.started_at, t.cost_usd, t.latency_ms,
           left(t.question, :preview) AS question_preview,
           left(t.answer, :preview) AS answer_preview,
           s1.score AS stage1_score, s2.score AS stage2_score,
           coalesce(s2.label, s1.label) AS label,
           coalesce(s1.routed_reason, 'none') AS routed_reason,
           pv.name AS prompt_name, mv.name AS model_name, rv.name AS retrieval_name
    FROM t
    LEFT JOIN s1 ON s1.trace_pk = t.id
    LEFT JOIN s2 ON s2.trace_pk = t.id
    LEFT JOIN versions pv ON pv.id = t.prompt_version_id
    LEFT JOIN versions mv ON mv.id = t.model_version_id
    LEFT JOIN versions rv ON rv.id = t.retrieval_version_id
)
SELECT *, count(*) OVER () AS total
FROM rows
WHERE (CAST(:min_score AS NUMERIC) IS NULL OR stage1_score >= CAST(:min_score AS NUMERIC))
  AND (CAST(:max_score AS NUMERIC) IS NULL OR stage1_score <= CAST(:max_score AS NUMERIC))
  AND (CAST(:routed_reason AS TEXT) IS NULL OR routed_reason = CAST(:routed_reason AS TEXT))
  AND (CAST(:label AS TEXT) IS NULL OR label = CAST(:label AS TEXT))
ORDER BY {order} {direction}, started_at DESC, trace_id
LIMIT :limit OFFSET :offset
"""


async def list_traces(
    session: AsyncSession,
    f: TraceFilter,
    *,
    page: int,
    size: int,
    sort_field: str,
    descending: bool,
    preview_chars: int = PREVIEW_CHARS,
) -> tuple[list[TraceListRow], int]:
    sql = _LIST.format(order=SORT_COLUMNS[sort_field], direction="DESC" if descending else "ASC")
    params: dict[str, Any] = {
        "start": f.window.start,
        "end": f.window.end,
        "prompt_version_id": f.prompt_version_id,
        "model_version_id": f.model_version_id,
        "retrieval_version_id": f.retrieval_version_id,
        "keyword": escape_like(f.keyword) if f.keyword else None,
        "min_score": f.min_score,
        "max_score": f.max_score,
        "routed_reason": f.routed_reason,
        "label": f.label,
        "preview": preview_chars,
        "limit": size,
        "offset": page * size,
    }
    result = (await session.execute(text(sql), params)).mappings().all()
    total = int(result[0]["total"]) if result else 0
    if not result and page > 0:
        # 범위를 넘은 페이지 — 전체 건수만 따로 센다
        count_params = {**params, "limit": 1, "offset": 0}
        first = (await session.execute(text(sql), count_params)).mappings().first()
        total = int(first["total"]) if first else 0
    rows = [TraceListRow(**{k: v for k, v in r.items() if k != "total"}) for r in result]
    return rows, total


@dataclass(frozen=True)
class TraceDetail:
    trace: Trace
    evaluations: list[Evaluation]
    spans: list[Span]
    versions: dict[str, Version | None]


async def get_trace(session: AsyncSession, trace_id: str) -> TraceDetail | None:
    trace = (
        await session.execute(select(Trace).where(Trace.trace_id == trace_id))
    ).scalar_one_or_none()
    if trace is None:
        return None
    evaluations = (
        (
            await session.execute(
                select(Evaluation)
                .where(Evaluation.trace_pk == trace.id)
                .order_by(Evaluation.stage, Evaluation.created_at, Evaluation.id)
            )
        )
        .scalars()
        .all()
    )
    spans = (
        (
            await session.execute(
                select(Span).where(Span.trace_pk == trace.id).order_by(Span.started_at, Span.id)
            )
        )
        .scalars()
        .all()
    )
    version_ids = {
        "prompt": trace.prompt_version_id,
        "model": trace.model_version_id,
        "retrieval": trace.retrieval_version_id,
    }
    found = {
        v.id: v
        for v in (
            await session.execute(
                select(Version).where(Version.id.in_([i for i in version_ids.values() if i]))
            )
        ).scalars()
    }
    versions = {k: found.get(i) if i else None for k, i in version_ids.items()}
    return TraceDetail(trace, list(evaluations), list(spans), versions)
