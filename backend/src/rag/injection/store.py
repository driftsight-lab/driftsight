"""주입 회차·이벤트·변경 이력 저장 (erd.md > 5.2 · 5.5, policies.md > 3.7).

- 교체 1건의 버전 등록, `version_changes(source=injection)`, `injection_events.applied_at`은 한
  트랜잭션이다. 이벤트가 적용됐다고 기록됐는데 변경 이력이 없는(또는 그 반대) 상태를 만들지 않는다
- 한 이벤트가 여러 종류를 바꾸면 종류 순(prompt → model → retrieval)으로 첫 변경 이력을 이벤트에
  연결한다(`uq_injection_events_version_change` — 변경 이력 1건은 이벤트 1건에만 연결)
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.rag.injection.runtime import KINDS
from src.shared.models import InjectionEvent, InjectionRun, VersionChange
from src.shared.models.enums import ChangeSource, InjectionStatus, VersionKind
from src.shared.version_registry import get_or_create_version
from src.shared.versioning import ConfigSnapshot, VersionRef


@dataclass(frozen=True)
class PlannedEvent:
    id: int
    planned_at: datetime
    change: dict[str, Any]
    is_decoy: bool
    applied_at: datetime | None


@dataclass(frozen=True)
class RunRecord:
    id: uuid.UUID
    scenario_id: str
    seed: int
    mode: str
    status: str
    started_at: datetime
    baseline: dict[str, Any]
    traffic: dict[str, Any]
    events: tuple[PlannedEvent, ...]


async def load_run(session: AsyncSession, run_id: uuid.UUID) -> RunRecord | None:
    run = await session.get(InjectionRun, run_id)
    if run is None:
        return None
    rows = await session.execute(
        select(InjectionEvent)
        .where(InjectionEvent.run_id == run_id)
        .order_by(InjectionEvent.planned_at, InjectionEvent.id)
    )
    events = tuple(
        PlannedEvent(e.id, e.planned_at, dict(e.change), e.is_decoy, e.applied_at)
        for e in rows.scalars()
    )
    return RunRecord(
        id=run.id,
        scenario_id=run.scenario_id,
        seed=run.seed,
        mode=run.mode,
        status=run.status,
        started_at=run.started_at,
        baseline=dict(run.baseline),
        traffic=dict(run.traffic),
        events=events,
    )


async def record_changes(
    session: AsyncSession,
    planned: dict[str, ConfigSnapshot],
    current: dict[str, int],
    *,
    actor: str,
    now: datetime,
) -> tuple[dict[str, VersionRef], list[int]]:
    """새 스냅샷을 버전으로 등록하고 `source=injection` 변경 이력을 남긴다.

    `current`는 종류별 현재 버전 id(직전 버전 = `from_version_id`, erd.md > 7 버전·변경 3).
    돌려주는 변경 이력 id 목록은 종류 순이다.
    """
    refs: dict[str, VersionRef] = {}
    change_ids: list[int] = []
    for kind in KINDS:
        snap = planned.get(kind)
        if snap is None:
            continue
        version = await get_or_create_version(session, snap, git_commit=None, now=now)
        refs[kind] = VersionRef(
            id=version.id,
            kind=VersionKind(version.kind),
            name=version.name,
            content_hash=version.content_hash,
        )
        if version.id == current.get(kind):
            continue  # 같은 버전 재적용은 변경이 아니다 (erd.md > 7 버전·변경 2)
        change = VersionChange(
            kind=kind,
            from_version_id=current.get(kind),
            to_version_id=version.id,
            source=ChangeSource.INJECTION.value,
            git_commit=None,
            actor=actor,
            changed_at=now,
        )
        session.add(change)
        await session.flush()
        change_ids.append(change.id)
    return refs, change_ids


async def mark_event_applied(
    session: AsyncSession, event_id: int, *, applied_at: datetime, version_change_id: int | None
) -> None:
    await session.execute(
        update(InjectionEvent)
        .where(InjectionEvent.id == event_id, InjectionEvent.applied_at.is_(None))
        .values(applied_at=applied_at, version_change_id=version_change_id)
    )


async def finish_run(
    session: AsyncSession, run_id: uuid.UUID, status: InjectionStatus, *, now: datetime
) -> None:
    """`RUNNING`인 회차만 끝낸다 — 이미 끝난 회차의 상태를 덮지 않는다."""
    await session.execute(
        update(InjectionRun)
        .where(InjectionRun.id == run_id, InjectionRun.status == InjectionStatus.RUNNING.value)
        .values(status=status.value, ended_at=now, updated_at=now)
    )
