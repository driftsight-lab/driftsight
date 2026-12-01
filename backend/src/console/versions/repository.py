"""버전·변경 이력 조회 — api.md > 4.2 · 4.3, erd.md > 5.2."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import TimeRange
from src.shared.models import Version


async def list_versions(
    session: AsyncSession, kind: str, *, page: int, size: int
) -> tuple[list[Version], int]:
    total = (
        await session.execute(select(func.count()).select_from(Version).where(Version.kind == kind))
    ).scalar_one()
    rows = (
        await session.execute(
            select(Version)
            .where(Version.kind == kind)
            .order_by(Version.created_at.desc(), Version.id.desc())
            .limit(size)
            .offset(page * size)
        )
    ).scalars()
    return list(rows), int(total)


async def get_version(session: AsyncSession, version_id: int) -> Version | None:
    return await session.get(Version, version_id)


@dataclass(frozen=True)
class ChangeDetailRow:
    id: int
    kind: str
    source: str
    from_id: int | None
    from_name: str | None
    to_id: int
    to_name: str
    git_commit: str | None
    actor: str | None
    changed_at: datetime


async def list_changes(
    session: AsyncSession, window: TimeRange, kind: str | None, source: str | None
) -> list[ChangeDetailRow]:
    rows = await session.execute(
        text(
            """
SELECT c.id, c.kind, c.source, fv.id AS from_id, fv.name AS from_name,
       tv.id AS to_id, tv.name AS to_name, c.git_commit, c.actor, c.changed_at
FROM version_changes c
JOIN versions tv ON tv.id = c.to_version_id
LEFT JOIN versions fv ON fv.id = c.from_version_id
WHERE c.changed_at >= :start AND c.changed_at < :end
  AND (CAST(:kind AS TEXT) IS NULL OR c.kind = CAST(:kind AS TEXT))
  AND (CAST(:source AS TEXT) IS NULL OR c.source = CAST(:source AS TEXT))
ORDER BY c.changed_at DESC, c.id DESC
"""
        ),
        {"start": window.start, "end": window.end, "kind": kind, "source": source},
    )
    return [ChangeDetailRow(**r._mapping) for r in rows]
