"""인시던트 조회·상태 변경 쿼리 — api.md > 5. 인시던트, erd.md > `incidents`·`agent_steps`."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import TimeRange
from src.shared.models import AgentStep, Incident, Notification, QualityWindow
from src.shared.models.enums import IncidentStatus

OPEN_STATUSES = (IncidentStatus.OPEN.value, IncidentStatus.INVESTIGATING.value)


async def list_incidents(
    session: AsyncSession,
    window: TimeRange,
    *,
    statuses: Sequence[str],
    metric: str | None,
    page: int,
    size: int,
) -> tuple[list[Incident], int]:
    """`detected_at`이 `[from, to)`인 인시던트(최신순)와 전체 건수."""
    conditions = [Incident.detected_at >= window.start, Incident.detected_at < window.end]
    if statuses:
        conditions.append(Incident.status.in_(statuses))
    if metric is not None:
        conditions.append(Incident.metric == metric)
    total = await session.scalar(select(func.count()).select_from(Incident).where(*conditions))
    rows = await session.scalars(
        select(Incident)
        .where(*conditions)
        .order_by(Incident.detected_at.desc(), Incident.id)
        .limit(size)
        .offset(page * size)
    )
    return list(rows), int(total or 0)


@dataclass(frozen=True)
class IncidentDetail:
    incident: Incident
    window_size_sec: int
    steps: list[AgentStep]
    notifications: list[Notification]


async def get_incident(session: AsyncSession, incident_id: uuid.UUID) -> IncidentDetail | None:
    row = (
        await session.execute(
            select(Incident, QualityWindow.window_size_sec)
            .join(QualityWindow, QualityWindow.id == Incident.trigger_window_id)
            .where(Incident.id == incident_id)
        )
    ).first()
    if row is None:
        return None
    steps = await session.scalars(
        select(AgentStep).where(AgentStep.incident_id == incident_id).order_by(AgentStep.step_no)
    )
    notifications = await session.scalars(
        select(Notification)
        .where(Notification.incident_id == incident_id)
        .order_by(Notification.created_at, Notification.id)
    )
    return IncidentDetail(row[0], int(row[1]), list(steps), list(notifications))


async def dismiss(session: AsyncSession, incident_id: uuid.UUID, at: datetime) -> bool:
    """열린 인시던트를 `DISMISSED`로. 이미 닫혔거나 없으면 `False`(조건부 갱신, api.md > 5.4)."""
    result = await session.execute(
        update(Incident)
        .where(Incident.id == incident_id, Incident.status.in_(OPEN_STATUSES))
        .values(status=IncidentStatus.DISMISSED.value, resolved_at=at, updated_at=at)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def exists(session: AsyncSession, incident_id: uuid.UUID) -> bool:
    return await session.scalar(select(Incident.id).where(Incident.id == incident_id)) is not None
