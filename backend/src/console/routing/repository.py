"""라우팅 정책 조회·시뮬레이션 입력 쿼리 — api.md > 6.1.1 · 6.2.

현재 정책은 워커와 같은 규칙으로 고른다(policies.md > 3.2): `version_changes`(kind=`routing`)의
가장 최근 변경이 가리키는 버전.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import TimeRange
from src.shared.models import Version, VersionChange
from src.shared.models.enums import VersionKind


@dataclass(frozen=True)
class LatestRouting:
    version_id: int
    config: dict[str, Any]
    source: str
    actor: str | None
    changed_at: datetime


async def latest_routing(session: AsyncSession) -> LatestRouting | None:
    stmt = (
        select(
            Version.id,
            Version.config,
            VersionChange.source,
            VersionChange.actor,
            VersionChange.changed_at,
        )
        .join(VersionChange, VersionChange.to_version_id == Version.id)
        .where(VersionChange.kind == VersionKind.ROUTING.value)
        .order_by(VersionChange.changed_at.desc(), VersionChange.id.desc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    return LatestRouting(row.id, dict(row.config or {}), row.source, row.actor, row.changed_at)


@dataclass(frozen=True)
class SimRow:
    """트레이스 1건: 최신 1단계 점수와 (있으면) 최신 2단계 결과."""

    score: float
    judged: bool
    hallucinated: bool | None  # None = 2단계 없음 또는 UNVERIFIABLE
    by_sample: bool
    stage2_cost: Decimal | None


_SIM_ROWS = """
WITH t AS (
    SELECT id FROM traces WHERE started_at >= :start AND started_at < :end
),
s1 AS (
    SELECT DISTINCT ON (trace_pk) trace_pk, score
    FROM evaluations
    WHERE stage = 1 AND trace_pk IN (SELECT id FROM t)
    ORDER BY trace_pk, created_at DESC, id DESC
),
s2 AS (
    SELECT DISTINCT ON (trace_pk) trace_pk, label, routed_reason, cost_usd
    FROM evaluations
    WHERE stage = 2 AND trace_pk IN (SELECT id FROM t)
    ORDER BY trace_pk, created_at DESC, id DESC
)
SELECT s1.score, s2.trace_pk IS NOT NULL AS judged, s2.label, s2.routed_reason, s2.cost_usd
FROM s1 LEFT JOIN s2 ON s2.trace_pk = s1.trace_pk
"""


async def simulation_rows(session: AsyncSession, window: TimeRange) -> list[SimRow]:
    result = await session.execute(text(_SIM_ROWS), {"start": window.start, "end": window.end})
    rows = []
    for r in result:
        hallucinated = None
        if r.label in ("HALLUCINATED", "SUPPORTED"):
            hallucinated = r.label == "HALLUCINATED"
        rows.append(
            SimRow(
                score=float(r.score),
                judged=bool(r.judged),
                hallucinated=hallucinated,
                by_sample=r.routed_reason == "sample",
                stage2_cost=r.cost_usd,
            )
        )
    return rows
