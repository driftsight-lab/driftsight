"""트레이스 응답 조립 — api.md > 3.2 · 3.3."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.errors import ApiError
from src.console.params import iso, num
from src.console.responses import page as page_body
from src.console.traces import repository
from src.console.traces.repository import TraceDetail, TraceFilter, TraceListRow
from src.shared.models import Evaluation, Span

# 잘림 표시 속성 — SDK가 상한 초과 시 남긴다(telemetry.md > 4.3)
TRUNCATED_ATTRS = {
    "question": "app.content.question_truncated",
    "answer": "app.content.answer_truncated",
    "contexts": "app.content.contexts_truncated",
}


def _versions_names(row: TraceListRow) -> dict[str, str | None] | None:
    names = {"prompt": row.prompt_name, "model": row.model_name, "retrieval": row.retrieval_name}
    return names if any(names.values()) else None


def list_item(row: TraceListRow) -> dict[str, Any]:
    return {
        "traceId": row.trace_id,
        "startedAt": iso(row.started_at),
        "questionPreview": row.question_preview,
        "answerPreview": row.answer_preview,
        "stage1Score": num(row.stage1_score, 4),
        "stage2Score": num(row.stage2_score, 4),
        "label": row.label,
        "routedReason": row.routed_reason,
        "costUsd": num(row.cost_usd),
        "latencyMs": row.latency_ms,
        "versions": _versions_names(row),
    }


def _context(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {"docId": None, "score": None, "text": str(item)}
    return {
        "docId": item.get("doc_id", item.get("docId")),
        "score": item.get("score"),
        "text": item.get("text"),
    }


def _evaluation(e: Evaluation) -> dict[str, Any]:
    spans = e.hallucination_spans
    return {
        "stage": e.stage,
        "evaluatorKey": e.evaluator_key,
        "score": num(e.score, 4),
        "label": e.label,
        "routedReason": e.routed_reason,
        "reason": e.reason_text,
        "spans": (
            [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in spans]
            if spans is not None
            else None
        ),
        "costUsd": num(e.cost_usd),
    }


def _span(s: Span) -> dict[str, Any]:
    return {
        "name": s.name,
        "kind": s.kind,
        "startedAt": iso(s.started_at),
        "endedAt": iso(s.ended_at),
        "durationMs": round((s.ended_at - s.started_at).total_seconds() * 1000, 1),
    }


def truncated_flags(spans: list[Span]) -> dict[str, bool]:
    flags = dict.fromkeys(TRUNCATED_ATTRS, False)
    for s in spans:
        attrs = s.attributes or {}
        for key, attr in TRUNCATED_ATTRS.items():
            if attrs.get(attr) is True:
                flags[key] = True
    return flags


def detail_body(d: TraceDetail) -> dict[str, Any]:
    t = d.trace
    versions = {
        kind: ({"id": v.id, "name": v.name} if v is not None else None)
        for kind, v in d.versions.items()
    }
    return {
        "traceId": t.trace_id,
        "question": t.question,
        "answer": t.answer,
        "contexts": [_context(c) for c in t.contexts] if t.contexts is not None else None,
        "status": t.status,
        "evaluations": [_evaluation(e) for e in d.evaluations],
        "spans": [_span(s) for s in d.spans],
        "versions": versions if any(versions.values()) else None,
        "usage": {"inputTokens": t.input_tokens, "outputTokens": t.output_tokens},
        "costUsd": num(t.cost_usd),
        "latencyMs": t.latency_ms,
        "injectionRunId": str(t.injection_run_id) if t.injection_run_id else None,
        "truncated": truncated_flags(d.spans),
    }


async def list_traces(
    session: AsyncSession,
    f: TraceFilter,
    *,
    page: int,
    size: int,
    sort_field: str,
    descending: bool,
) -> dict[str, Any]:
    rows, total = await repository.list_traces(
        session, f, page=page, size=size, sort_field=sort_field, descending=descending
    )
    return page_body([list_item(r) for r in rows], page=page, size=size, total=total)


async def get_trace(session: AsyncSession, trace_id: str) -> dict[str, Any]:
    detail = await repository.get_trace(session, trace_id)
    if detail is None:
        raise ApiError("TRACE_NOT_FOUND")
    return detail_body(detail)
