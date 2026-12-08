"""Drift Monitor 저장 계층 — `quality_windows` 기록과 창 집계 입력 조회 (erd.md > 5.4).

- 창 배분은 `traces.started_at`의 `[start, end)`다(policies.md > 3.4).
- 트레이스마다 단계별 최신 평가 1건을 골라 품질 점수로 바꾼다(api.md 2장과 같은 규칙).
  품질 점수 = stage 2가 있으면 그 값, 없으면 `1 − stage 1`. 1단계가 없는 트레이스는 세지 않는다.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import AgentStep, Incident, Notification, QualityWindow
from src.shared.models.enums import EvalLabel, IncidentStatus, NotificationStatus
from src.shared.models.monitoring import OPEN_INCIDENT_WHERE

_SAMPLES_SQL = """
WITH t AS (
    SELECT id, started_at FROM traces
    WHERE started_at >= :start AND started_at < :end
),
s1 AS (
    SELECT DISTINCT ON (trace_pk) trace_pk, score, label
    FROM evaluations
    WHERE stage = 1 AND trace_pk IN (SELECT id FROM t)
    ORDER BY trace_pk, created_at DESC, id DESC
),
s2 AS (
    SELECT DISTINCT ON (trace_pk) trace_pk, score, label
    FROM evaluations
    WHERE stage = 2 AND trace_pk IN (SELECT id FROM t)
    ORDER BY trace_pk, created_at DESC, id DESC
)
SELECT t.started_at,
       CASE WHEN s2.trace_pk IS NOT NULL THEN s2.score ELSE 1 - s1.score END AS quality,
       coalesce(s2.label, s1.label) = :hallucinated AS hallucinated{vector_col}
FROM t
JOIN s1 ON s1.trace_pk = t.id
LEFT JOIN s2 ON s2.trace_pk = t.id{vector_join}
ORDER BY t.started_at
"""
_SAMPLES = text(_SAMPLES_SQL.format(vector_col="", vector_join=""))
# 임베딩 거리 판정용: 같은 model_name의 임베딩만 붙인다(erd.md > embeddings 비고). 없으면 NULL
_SAMPLES_WITH_EMBEDDINGS = text(
    _SAMPLES_SQL.format(
        vector_col=",\n       em.vector::real[] AS vector",
        vector_join="\nLEFT JOIN embeddings em ON em.trace_pk = t.id AND em.model_name = :model",
    )
)

# 같은 지표·판정기 인시던트(DISMISSED 제외)의 트리거 창 시작 ~ resolved_at 구간은 baseline에서 뺀다
_BASELINE = text(
    """
SELECT qw.window_start, qw.window_end
FROM quality_windows qw
WHERE qw.metric = :metric
  AND qw.detector_name = :detector
  AND qw.window_size_sec = :size
  AND qw.window_start < :before
  AND qw.is_drift = false
  AND qw.sample_count >= :min_samples
  AND NOT EXISTS (
      SELECT 1
      FROM incidents i
      JOIN quality_windows tw ON tw.id = i.trigger_window_id
      WHERE i.metric = qw.metric
        AND i.detector_name = qw.detector_name
        AND i.status <> :dismissed
        AND qw.window_start >= tw.window_start
        AND (i.resolved_at IS NULL OR qw.window_start < i.resolved_at)
  )
ORDER BY qw.window_start DESC
LIMIT :limit
"""
)


@dataclass(frozen=True)
class TraceSample:
    started_at: datetime
    quality: float
    hallucinated: bool
    embedding: tuple[float, ...] | None = None  # 임베딩을 요청했고 같은 모델 임베딩이 있을 때만


@dataclass(frozen=True)
class WindowRecord:
    """`quality_windows` 1행. 판정 보류는 `is_drift=false`, `drift_score=None`."""

    metric: str
    detector_name: str
    window_start: datetime
    window_end: datetime
    window_size_sec: int
    sample_count: int
    mean_score: Decimal | None
    hallucination_rate: Decimal | None
    drift_score: Decimal | None
    detector_config: dict[str, Any] | None
    is_drift: bool
    computed_at: datetime


async def samples(
    session: AsyncSession, start: datetime, end: datetime, *, embedding_model: str | None = None
) -> list[TraceSample]:
    """`[start, end)`에 시작한 트레이스 중 1단계 검사가 끝난 것의 점수(시작 시각 순).

    `embedding_model`을 주면 그 `model_name`의 응답 임베딩도 함께 읽는다. 임베딩이 아직 없거나
    다른 모델로 만든 트레이스는 `embedding=None`이다.
    """
    params = {"start": start, "end": end, "hallucinated": EvalLabel.HALLUCINATED.value}
    if embedding_model is None:
        rows = await session.execute(_SAMPLES, params)
        return [
            TraceSample(r.started_at, float(r.quality), bool(r.hallucinated)) for r in rows.all()
        ]
    rows = await session.execute(_SAMPLES_WITH_EMBEDDINGS, {**params, "model": embedding_model})
    return [
        TraceSample(
            r.started_at,
            float(r.quality),
            bool(r.hallucinated),
            None if r.vector is None else tuple(float(x) for x in r.vector),
        )
        for r in rows.all()
    ]


async def baseline_windows(
    session: AsyncSession,
    *,
    metric: str,
    detector: str,
    window_sec: int,
    before: datetime,
    limit: int,
    min_samples: int,
) -> list[tuple[datetime, datetime]]:
    """`before` 이전의 정상 창(최근순 최대 `limit`개). policies.md > 3.4 baseline 기준.

    baseline 부족으로 보류된 창도 표본이 `min_samples` 이상이면 넣는다 — 빼면 판정 기록이
    없는 환경에서 baseline이 영원히 차지 않는다.
    """
    rows = await session.execute(
        _BASELINE,
        {
            "metric": metric,
            "detector": detector,
            "size": window_sec,
            "before": before,
            "dismissed": IncidentStatus.DISMISSED.value,
            "limit": limit,
            "min_samples": min_samples,
        },
    )
    return [(r.window_start, r.window_end) for r in rows.all()]


async def last_recorded_start(
    session: AsyncSession, pairs: list[tuple[str, str]], window_sec: int
) -> datetime | None:
    """판정 쌍 중 하나라도 기록한 가장 최근 창 시작. 기록이 하나도 없으면 `None`.

    판정기 입력 오류로 건너뛴 쌍 때문에 같은 창을 매번 다시 판정하지 않도록 최댓값을 쓴다.
    """
    if not pairs:
        return None
    match = [
        (QualityWindow.metric == metric) & (QualityWindow.detector_name == detector)
        for metric, detector in pairs
    ]
    return await session.scalar(
        select(func.max(QualityWindow.window_start)).where(
            QualityWindow.window_size_sec == window_sec, or_(*match)
        )
    )


async def insert_window(session: AsyncSession, record: WindowRecord) -> int | None:
    """1행을 넣고 id를 돌려준다. 같은 창이 이미 있으면(`uq_quality_windows`) `None`."""
    stmt = (
        insert(QualityWindow)
        .values(**record.__dict__)
        .on_conflict_do_nothing(constraint="uq_quality_windows")
        .returning(QualityWindow.id)
    )
    return await session.scalar(stmt)


# --- 인시던트 (erd.md > incidents, policies.md > 3.4 · 4) ---

_OPEN = (IncidentStatus.OPEN.value, IncidentStatus.INVESTIGATING.value)


@dataclass(frozen=True)
class OpenIncident:
    id: uuid.UUID
    trigger_window_start: datetime


async def open_incident(session: AsyncSession, metric: str, detector: str) -> OpenIncident | None:
    """같은 지표·판정기로 열린(`OPEN`·`INVESTIGATING`) 인시던트. 행을 잠가 동시 종료를 막는다."""
    row = (
        await session.execute(
            select(Incident.id, QualityWindow.window_start)
            .join(QualityWindow, QualityWindow.id == Incident.trigger_window_id)
            .where(
                Incident.metric == metric,
                Incident.detector_name == detector,
                Incident.status.in_(_OPEN),
            )
            .with_for_update(of=Incident)
        )
    ).first()
    return None if row is None else OpenIncident(row.id, row.window_start)


async def incident_detected_since(
    session: AsyncSession, metric: str, detector: str, since: datetime
) -> bool:
    """쿨다운 판단 — `since` 이후 감지된 같은 지표·판정기 인시던트가 있는가(상태 무관)."""
    found = await session.scalar(
        select(Incident.id)
        .where(
            Incident.metric == metric,
            Incident.detector_name == detector,
            Incident.detected_at > since,
        )
        .limit(1)
    )
    return found is not None


async def insert_incident(
    session: AsyncSession,
    *,
    metric: str,
    detector: str,
    trigger_window_id: int,
    detected_at: datetime,
    estimated_start_at: datetime,
) -> uuid.UUID | None:
    """`OPEN` 인시던트를 만든다. 동시에 열린 같은 지표·판정기가 있으면(`uq_incidents_open_metric`)
    `None`."""
    incident_id = uuid.uuid4()
    stmt = (
        insert(Incident)
        .values(
            id=incident_id,
            metric=metric,
            detector_name=detector,
            trigger_window_id=trigger_window_id,
            detected_at=detected_at,
            estimated_start_at=estimated_start_at,
            status=IncidentStatus.OPEN.value,
            agent_result=None,
            agent_fallback=False,
            top1_version_change_id=None,
            resolved_at=None,
            created_at=detected_at,
            updated_at=None,
        )
        .on_conflict_do_nothing(
            index_elements=["metric", "detector_name"], index_where=text(OPEN_INCIDENT_WHERE)
        )
        .returning(Incident.id)
    )
    return await session.scalar(stmt)


async def latest_verdicts_after(
    session: AsyncSession,
    *,
    metric: str,
    detector: str,
    window_sec: int,
    after: datetime,
    limit: int,
) -> list[tuple[bool, bool]]:
    """`after` 이후 창의 (판정됨, 저하) — 최근순. 판정됨 = `drift_score IS NOT NULL`."""
    rows = await session.execute(
        select(QualityWindow.drift_score.is_not(None), QualityWindow.is_drift)
        .where(
            QualityWindow.metric == metric,
            QualityWindow.detector_name == detector,
            QualityWindow.window_size_sec == window_sec,
            QualityWindow.window_start > after,
        )
        .order_by(QualityWindow.window_start.desc())
        .limit(limit)
    )
    return [(bool(judged), bool(drift)) for judged, drift in rows.all()]


async def resolve_incident(session: AsyncSession, incident_id: uuid.UUID, at: datetime) -> bool:
    """열린 인시던트를 `RESOLVED`로. 이미 닫혔으면 `False`."""
    result = await session.execute(
        update(Incident)
        .where(Incident.id == incident_id, Incident.status.in_(_OPEN))
        .values(status=IncidentStatus.RESOLVED.value, resolved_at=at, updated_at=at)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


# --- 원인 분석 조사 (policies.md > 3.5 · 4, api.md > 13) ---


@dataclass(frozen=True)
class IncidentForAgent:
    id: uuid.UUID
    metric: str
    detector_name: str
    detected_at: datetime
    estimated_start_at: datetime | None


_AGENT_COLUMNS = (
    Incident.id,
    Incident.metric,
    Incident.detector_name,
    Incident.detected_at,
    Incident.estimated_start_at,
)


async def claim_open_incidents(session: AsyncSession, at: datetime) -> list[IncidentForAgent]:
    """조사가 시작되지 않은 `OPEN`을 `INVESTIGATING`으로 선점한다. 이미 선점된 행은 건너뛴다."""
    pending = (
        select(Incident.id)
        .where(Incident.status == IncidentStatus.OPEN.value, Incident.agent_result.is_(None))
        .with_for_update(skip_locked=True)
    )
    rows = await session.execute(
        update(Incident)
        .where(Incident.id.in_(pending.scalar_subquery()))
        .values(status=IncidentStatus.INVESTIGATING.value, updated_at=at)
        .returning(*_AGENT_COLUMNS)
    )
    return [IncidentForAgent(**r._mapping) for r in rows.all()]


async def stale_investigations(session: AsyncSession, before: datetime) -> list[IncidentForAgent]:
    """`INVESTIGATING`에서 `before` 이전부터 결과 없이 머문 인시던트."""
    rows = await session.execute(
        select(*_AGENT_COLUMNS).where(
            Incident.status == IncidentStatus.INVESTIGATING.value,
            Incident.agent_result.is_(None),
            Incident.updated_at < before,
        )
    )
    return [IncidentForAgent(**r._mapping) for r in rows.all()]


async def save_investigation(
    session: AsyncSession,
    incident_id: uuid.UUID,
    *,
    result: dict[str, Any],
    fallback: bool,
    top1_change_id: int | None,
    estimated_start_at: datetime | None,
    steps: list[dict[str, Any]],
    at: datetime,
) -> bool:
    """조사 결과를 저장하고 `RESOLVED`로 닫는다. 조사 중이 아니면(자동 종료·오탐·이미 저장)
    아무것도 쓰지 않고 `False`."""
    current = (
        await session.execute(
            select(Incident.estimated_start_at)
            .where(
                Incident.id == incident_id,
                Incident.status == IncidentStatus.INVESTIGATING.value,
                Incident.agent_result.is_(None),
            )
            .with_for_update()
        )
    ).first()
    if current is None:
        return False
    if steps:
        await session.execute(
            insert(AgentStep), [{**step, "incident_id": incident_id} for step in steps]
        )
    values: dict[str, Any] = {
        "agent_result": result,
        "agent_fallback": fallback,
        "top1_version_change_id": top1_change_id,
        "status": IncidentStatus.RESOLVED.value,
        "resolved_at": at,
        "updated_at": at,
    }
    if estimated_start_at is not None and (
        current.estimated_start_at is None or estimated_start_at < current.estimated_start_at
    ):
        values["estimated_start_at"] = estimated_start_at
    await session.execute(update(Incident).where(Incident.id == incident_id).values(**values))
    return True


# --- 알림 (erd.md > notifications, policies.md > 3.6) ---


@dataclass(frozen=True)
class IncidentNotice:
    """알림 본문을 만들 인시던트·트리거 창 값."""

    id: uuid.UUID
    metric: str
    detector_name: str
    status: str
    detected_at: datetime
    window_start: datetime
    mean_score: Decimal | None
    hallucination_rate: Decimal | None
    drift_score: Decimal | None
    detector_config: dict[str, Any] | None


async def incident_notice(session: AsyncSession, incident_id: uuid.UUID) -> IncidentNotice | None:
    """알림 본문용 인시던트·트리거 창 값. 조사가 끝나 `RESOLVED`가 된 뒤에도 읽는다."""
    row = (
        await session.execute(
            select(
                Incident.id,
                Incident.metric,
                Incident.detector_name,
                Incident.status,
                Incident.detected_at,
                QualityWindow.window_start,
                QualityWindow.mean_score,
                QualityWindow.hallucination_rate,
                QualityWindow.drift_score,
                QualityWindow.detector_config,
            )
            .join(QualityWindow, QualityWindow.id == Incident.trigger_window_id)
            .where(Incident.id == incident_id)
        )
    ).first()
    return None if row is None else IncidentNotice(**row._mapping)


async def notification_since(session: AsyncSession, dedup_key: str, since: datetime) -> bool:
    """쿨다운 판단 — `since` 이후 같은 `dedup_key`로 만든 알림이 있는가."""
    found = await session.scalar(
        select(Notification.id)
        .where(Notification.dedup_key == dedup_key, Notification.created_at > since)
        .limit(1)
    )
    return found is not None


async def insert_notification(
    session: AsyncSession,
    *,
    incident_id: uuid.UUID,
    channel: str,
    dedup_key: str,
    payload: dict[str, Any],
    at: datetime,
) -> int | None:
    """`PENDING` 알림 행. 같은 인시던트·채널이 이미 있으면(`uq_notifications_incident_channel`)
    `None`."""
    stmt = (
        insert(Notification)
        .values(
            incident_id=incident_id,
            channel=channel,
            dedup_key=dedup_key,
            status=NotificationStatus.PENDING.value,
            payload=payload,
            error_message=None,
            sent_at=None,
            created_at=at,
            updated_at=None,
        )
        .on_conflict_do_nothing(constraint="uq_notifications_incident_channel")
        .returning(Notification.id)
    )
    return await session.scalar(stmt)


async def finish_notification(
    session: AsyncSession,
    notification_id: int,
    *,
    sent: bool,
    at: datetime,
    error: str | None = None,
) -> None:
    status = NotificationStatus.SENT if sent else NotificationStatus.FAILED
    await session.execute(
        update(Notification)
        .where(Notification.id == notification_id)
        .values(
            status=status.value,
            sent_at=at if sent else None,
            error_message=error,
            updated_at=at,
        )
    )
