"""인시던트 응답 조립 — api.md > 5.2 목록 · 5.3 상세 · 5.4 상태 변경.

원인 후보·요약은 `incidents.agent_result`(erd.md `incidents` 비고), 조사 과정은 `agent_steps`,
타임라인·변경 이력은 대시보드·버전 API와 같은 쿼리로 만든다.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.errors import ApiError
from src.console.incidents import repository
from src.console.incidents.repository import IncidentDetail
from src.console.metrics import repository as metrics_repo
from src.console.metrics.service import point_body
from src.console.params import TimeRange, iso
from src.console.responses import page as page_body
from src.console.versions.service import list_changes
from src.shared.models import AgentStep, Incident, Notification

logger = logging.getLogger(__name__)

TIMELINE_BEFORE = timedelta(hours=2)  # api.md > 5.3 — 저하 시작 2시간 전부터
TIMELINE_AFTER = timedelta(minutes=30)  # 종료(또는 현재) 30분 뒤까지


def _result(incident: Incident) -> dict[str, Any]:
    return incident.agent_result or {}


def top1_summary(incident: Incident) -> str | None:
    candidates = _result(incident).get("candidates") or []
    return str(candidates[0]["label"]) if candidates else None


def list_item(incident: Incident) -> dict[str, Any]:
    return {
        "incidentId": str(incident.id),
        "metric": incident.metric,
        "detectorName": incident.detector_name,
        "status": incident.status,
        "detectedAt": iso(incident.detected_at),
        "estimatedStartAt": iso(incident.estimated_start_at),
        "resolvedAt": iso(incident.resolved_at),
        "top1Summary": top1_summary(incident),
        "agentFallback": incident.agent_fallback,
    }


async def list_incidents(
    session: AsyncSession,
    window: TimeRange,
    *,
    statuses: list[str],
    metric: str | None,
    page: int,
    size: int,
) -> dict[str, Any]:
    rows, total = await repository.list_incidents(
        session, window, statuses=statuses, metric=metric, page=page, size=size
    )
    return page_body([list_item(r) for r in rows], page=page, size=size, total=total)


def timeline_range(incident: Incident, now: datetime) -> TimeRange:
    start = (incident.estimated_start_at or incident.detected_at) - TIMELINE_BEFORE
    return TimeRange(start, (incident.resolved_at or now) + TIMELINE_AFTER)


def candidate_body(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "rank": c.get("rank"),
        "changeId": c.get("change_id"),
        "label": c.get("label"),
        "confidence": c.get("confidence"),
        "evidence": c.get("evidence"),
        "evidenceTraceIds": list(c.get("evidence_trace_ids") or []),
    }


def step_body(s: AgentStep) -> dict[str, Any]:
    return {
        "stepNo": s.step_no,
        "toolName": s.tool_name,
        "toolArgs": s.tool_args,
        "resultSummary": s.tool_result,
        "errorMessage": s.error_message,
        "usage": {"inputTokens": s.input_tokens, "outputTokens": s.output_tokens},
    }


def notification_body(n: Notification) -> dict[str, Any]:
    return {"channel": n.channel, "status": n.status, "sentAt": iso(n.sent_at)}


async def get_incident(session: AsyncSession, incident_id: uuid.UUID, now: datetime) -> Any:
    detail: IncidentDetail | None = await repository.get_incident(session, incident_id)
    if detail is None:
        raise ApiError("INCIDENT_NOT_FOUND")
    incident = detail.incident
    window = timeline_range(incident, now)
    rows = await metrics_repo.windows(
        session,
        window,
        metric=incident.metric,
        detector_name=incident.detector_name,
        window_size_sec=detail.window_size_sec,
    )
    result = _result(incident)
    return {
        **list_item(incident),
        "timeline": [
            {
                "windowStart": (p := point_body(r, incident.metric))["windowStart"],
                "value": p["value"],
                "sampleCount": p["sampleCount"],
                "isDrift": p["isDrift"],
            }
            for r in rows
        ],
        "changes": await list_changes(session, window, None, None),
        "causeCandidates": [candidate_body(c) for c in result.get("candidates") or []],
        "agentSummary": result.get("summary"),
        "fallbackReason": result.get("fallback_reason"),
        "investigation": [step_body(s) for s in detail.steps],
        "notifications": [notification_body(n) for n in detail.notifications],
    }


async def dismiss(
    session: AsyncSession, incident_id: uuid.UUID, *, note: str | None, actor: str, at: datetime
) -> dict[str, Any]:
    if not await repository.dismiss(session, incident_id, at):
        if not await repository.exists(session, incident_id):
            raise ApiError("INCIDENT_NOT_FOUND")
        raise ApiError("INCIDENT_ALREADY_CLOSED")
    # note는 저장 컬럼이 없어 로그에만 남긴다(api.md > 5.4)
    logger.info("incident %s dismissed by %s note=%r", incident_id, actor, note)
    return {"incidentId": str(incident_id), "status": "DISMISSED", "resolvedAt": iso(at)}
