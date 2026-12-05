"""실험 도메인 — injection_runs, injection_events (erd.md > 5.5).

injection_events는 [IMMUTABLE]이며 원인 지목 평가의 정답 라벨이다.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import CHAR

from src.shared.db import Base
from src.shared.models.enums import InjectionMode, InjectionStatus, check_in
from src.shared.models.version import TIMESTAMPTZ


class InjectionRun(Base):
    __tablename__ = "injection_runs"
    __table_args__ = (
        CheckConstraint(check_in("mode", InjectionMode), name="ck_injection_runs_mode"),
        CheckConstraint(check_in("status", InjectionStatus), name="ck_injection_runs_status"),
        Index("idx_injection_runs_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    scenario_id: Mapped[str] = mapped_column(String(100))
    scenario_hash: Mapped[str] = mapped_column(CHAR(64))
    seed: Mapped[int] = mapped_column(Integer)
    baseline: Mapped[dict[str, Any]] = mapped_column(JSONB)
    traffic: Mapped[dict[str, Any]] = mapped_column(JSONB)
    mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    ended_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)


Index("idx_injection_runs_scenario", InjectionRun.scenario_id, InjectionRun.started_at.desc())


class InjectionEvent(Base):
    __tablename__ = "injection_events"
    __table_args__ = (
        UniqueConstraint("version_change_id", name="uq_injection_events_version_change"),
        Index("idx_injection_events_run", "run_id", "planned_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("injection_runs.id", ondelete="RESTRICT"))
    planned_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
    applied_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ)
    change: Mapped[dict[str, Any]] = mapped_column(JSONB)
    is_decoy: Mapped[bool] = mapped_column(Boolean)
    version_change_id: Mapped[int | None] = mapped_column(
        ForeignKey("version_changes.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPTZ)
