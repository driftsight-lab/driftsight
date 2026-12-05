"""주입 회차 저장·조회 (erd.md > 5.5, api.md > 9).

동시 1건 검사(8.2-9)는 트랜잭션 advisory lock 안에서 `RUNNING` 행을 센다. 동시에 들어온 두
요청 중 뒤의 것은 앞 트랜잭션이 커밋할 때까지 기다렸다가 `RUNNING` 행을 보게 된다.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import InjectionEvent, InjectionRun
from src.shared.models.enums import InjectionStatus

_LOCK_KEY = "driftsight.injection.start"


@dataclass(frozen=True)
class NewEvent:
    planned_at: datetime
    change: dict[str, Any]
    is_decoy: bool


@dataclass(frozen=True)
class RunFilter:
    scenario_id: str | None = None
    mode: str | None = None
    status: str | None = None


async def lock_and_check_running(session: AsyncSession) -> bool:
    """잠금을 잡고, 이미 `RUNNING` 회차가 있으면 True."""
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(_LOCK_KEY))))
    found = await session.execute(
        select(InjectionRun.id).where(InjectionRun.status == InjectionStatus.RUNNING.value).limit(1)
    )
    return found.first() is not None


async def insert_run(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    scenario_id: str,
    scenario_hash: str,
    seed: int,
    mode: str,
    baseline: dict[str, Any],
    traffic: dict[str, Any],
    started_at: datetime,
    events: list[NewEvent],
) -> None:
    session.add(
        InjectionRun(
            id=run_id,
            scenario_id=scenario_id,
            scenario_hash=scenario_hash,
            seed=seed,
            baseline=baseline,
            traffic=traffic,
            mode=mode,
            status=InjectionStatus.RUNNING.value,
            started_at=started_at,
            created_at=started_at,
        )
    )
    await session.flush()  # 관계 매핑이 없어 회차를 먼저 내보낸다 (injection_events FK)
    session.add_all(
        InjectionEvent(
            run_id=run_id,
            planned_at=e.planned_at,
            change=e.change,
            is_decoy=e.is_decoy,
            created_at=started_at,
        )
        for e in events
    )
    await session.flush()


async def abort_run(session: AsyncSession, run_id: uuid.UUID, now: datetime) -> None:
    await session.execute(
        update(InjectionRun)
        .where(InjectionRun.id == run_id, InjectionRun.status == InjectionStatus.RUNNING.value)
        .values(status=InjectionStatus.ABORTED.value, ended_at=now, updated_at=now)
    )


def _filtered(stmt: Any, f: RunFilter) -> Any:
    if f.scenario_id:
        stmt = stmt.where(InjectionRun.scenario_id == f.scenario_id)
    if f.mode:
        stmt = stmt.where(InjectionRun.mode == f.mode)
    if f.status:
        stmt = stmt.where(InjectionRun.status == f.status)
    return stmt


async def list_runs(
    session: AsyncSession, f: RunFilter, *, page: int, size: int
) -> tuple[list[InjectionRun], int]:
    total = (
        await session.execute(_filtered(select(func.count()).select_from(InjectionRun), f))
    ).scalar_one()
    rows = await session.execute(
        _filtered(select(InjectionRun), f)
        .order_by(InjectionRun.started_at.desc(), InjectionRun.id)
        .offset(page * size)
        .limit(size)
    )
    return list(rows.scalars()), int(total)


async def get_run(
    session: AsyncSession, run_id: uuid.UUID
) -> tuple[InjectionRun, list[InjectionEvent]] | None:
    run = await session.get(InjectionRun, run_id)
    if run is None:
        return None
    events = await session.execute(
        select(InjectionEvent)
        .where(InjectionEvent.run_id == run_id)
        .order_by(InjectionEvent.planned_at, InjectionEvent.id)
    )
    return run, list(events.scalars())
