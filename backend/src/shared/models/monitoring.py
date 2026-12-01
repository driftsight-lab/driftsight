"""감시·분석 도메인 — quality_windows, incidents, agent_steps, notifications (erd.md > 5.4).

quality_windows·agent_steps는 [IMMUTABLE]. incidents·notifications만 상태가 바뀐다.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db import Base
from src.shared.models.enums import (
    DetectorName,
    IncidentStatus,
    McpTool,
    NotificationChannel,
    NotificationStatus,
    QualityMetric,
    check_in,
)
from src.shared.models.version import TIMESTAMPTZ

# 열린 인시던트 — 같은 지표·판정기로 동시에 둘 생기지 않게 하는 부분 UNIQUE 조건 (erd.md > 7)
OPEN_INCIDENT_WHERE = "status IN ('OPEN','INVESTIGATING')"


class QualityWindow(Base):
    __tablename__ = "quality_windows"
    __table_args__ = (
        UniqueConstraint(
            "metric", "detector_name", "window_size_sec", "window_start", name="uq_quality_windows"
        ),
        CheckConstraint(check_in("metric", QualityMetric), name="ck_quality_windows_metric"),
        CheckConstraint(
            check_in("detector_name", DetectorName), name="ck_quality_windows_detector"
        ),
        CheckConstraint("window_size_sec > 0", name="ck_quality_windows_size"),
        CheckConstraint("sample_count >= 0", name="ck_quality_windows_sample_count"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    metric: Mapped[str] = mapped_column(String(50))
    window_start: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    window_end: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    window_size_sec: Mapped[int] = mapped_column(Integer)
    sample_count: Mapped[int] = mapped_column(Integer)
    mean_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    hallucination_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    drift_score: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    detector_name: Mapped[str] = mapped_column(String(50))
    detector_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    is_drift: Mapped[bool] = mapped_column(Boolean)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)


Index("idx_quality_windows_series", QualityWindow.metric, QualityWindow.window_start.desc())
Index(
    "idx_quality_windows_drift",
    QualityWindow.is_drift,
    QualityWindow.window_start.desc(),
    postgresql_where=text("is_drift = true"),
)


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(check_in("metric", QualityMetric), name="ck_incidents_metric"),
        CheckConstraint(check_in("detector_name", DetectorName), name="ck_incidents_detector"),
        CheckConstraint(check_in("status", IncidentStatus), name="ck_incidents_status"),
        Index(
            "uq_incidents_open_metric",
            "metric",
            "detector_name",
            unique=True,
            postgresql_where=text(OPEN_INCIDENT_WHERE),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    metric: Mapped[str] = mapped_column(String(50))
    detector_name: Mapped[str] = mapped_column(String(50))
    trigger_window_id: Mapped[int] = mapped_column(
        ForeignKey("quality_windows.id", ondelete="RESTRICT")
    )
    detected_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    estimated_start_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    status: Mapped[str] = mapped_column(String(20))
    agent_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    agent_fallback: Mapped[bool] = mapped_column(Boolean)
    top1_version_change_id: Mapped[int | None] = mapped_column(
        ForeignKey("version_changes.id", ondelete="RESTRICT")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)


Index("idx_incidents_detected_at", Incident.detected_at.desc())
Index("idx_incidents_status", Incident.status, Incident.detected_at.desc())


class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (
        UniqueConstraint("incident_id", "step_no", name="uq_agent_steps_order"),
        CheckConstraint("step_no >= 1", name="ck_agent_steps_step_no"),
        CheckConstraint(check_in("tool_name", McpTool), name="ck_agent_steps_tool"),
        CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0", name="ck_agent_steps_input_tokens"
        ),
        CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0", name="ck_agent_steps_output_tokens"
        ),
        Index("idx_agent_steps_incident", "incident_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="RESTRICT"))
    step_no: Mapped[int] = mapped_column(SmallInteger)
    tool_name: Mapped[str] = mapped_column(String(50))
    tool_args: Mapped[dict[str, Any]] = mapped_column(JSONB)
    tool_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("incident_id", "channel", name="uq_notifications_incident_channel"),
        CheckConstraint(check_in("channel", NotificationChannel), name="ck_notifications_channel"),
        CheckConstraint(check_in("status", NotificationStatus), name="ck_notifications_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="RESTRICT"))
    channel: Mapped[str] = mapped_column(String(20))
    dedup_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    error_message: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)


Index("idx_notifications_dedup", Notification.dedup_key, Notification.created_at.desc())
