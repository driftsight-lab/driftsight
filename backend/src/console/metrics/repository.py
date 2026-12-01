"""대시보드 집계 쿼리 — api.md > 2. 품질 지표.

트레이스마다 단계별 최신 평가 1건을 골라(`DISTINCT ON`) 점수를 변환한다.
기간 조건은 `traces.started_at`의 `[from, to)`다(`idx_traces_started_at`).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import TimeRange

# 기간 안 트레이스 + 단계별 최신 평가 + 트레이스별 검사 비용 합계
_SCORED = """
WITH t AS (
    SELECT id, cost_usd, latency_ms, prompt_version_id, started_at
    FROM traces
    WHERE started_at >= :start AND started_at < :end
      AND (CAST(:prompt_version_id AS BIGINT) IS NULL
           OR prompt_version_id = CAST(:prompt_version_id AS BIGINT))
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
),
ec AS (
    SELECT trace_pk, sum(cost_usd) AS cost,
           count(*) FILTER (WHERE stage = 2) AS judged,
           coalesce(sum(cost_usd) FILTER (WHERE stage = 2), 0) AS judge_cost
    FROM evaluations
    WHERE trace_pk IN (SELECT id FROM t)
    GROUP BY trace_pk
),
scored AS (
    SELECT t.*,
           s1.trace_pk IS NOT NULL AS evaluated,
           s2.trace_pk IS NOT NULL AS judged_latest,
           CASE WHEN s2.trace_pk IS NOT NULL THEN s2.score
                WHEN s1.trace_pk IS NOT NULL THEN 1 - s1.score END AS quality,
           coalesce(s2.label, s1.label) AS final_label,
           coalesce(ec.cost, 0) AS eval_cost,
           coalesce(ec.judged, 0) AS judged_count,
           coalesce(ec.judge_cost, 0) AS judge_cost
    FROM t
    LEFT JOIN s1 ON s1.trace_pk = t.id
    LEFT JOIN s2 ON s2.trace_pk = t.id
    LEFT JOIN ec ON ec.trace_pk = t.id
)
"""


@dataclass(frozen=True)
class SummaryRow:
    trace_count: int
    evaluated: int
    hallucinated: int
    judged: int
    avg_quality: Decimal | None
    generation_cost: Decimal
    evaluation_cost: Decimal
    p95_latency: float | None


async def summary(
    session: AsyncSession, window: TimeRange, prompt_version_id: int | None
) -> SummaryRow:
    sql = (
        _SCORED
        + """
SELECT count(*) AS trace_count,
       count(*) FILTER (WHERE evaluated) AS evaluated,
       count(*) FILTER (WHERE evaluated AND final_label = 'HALLUCINATED') AS hallucinated,
       count(*) FILTER (WHERE evaluated AND judged_latest) AS judged,
       avg(quality) AS avg_quality,
       coalesce(sum(cost_usd), 0) AS generation_cost,
       coalesce(sum(eval_cost), 0) AS evaluation_cost,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency
FROM scored
"""
    )
    row = (
        await session.execute(
            text(sql),
            {"start": window.start, "end": window.end, "prompt_version_id": prompt_version_id},
        )
    ).one()
    return SummaryRow(**row._mapping)


@dataclass(frozen=True)
class CostGroupRow:
    key: Any
    label: str | None
    trace_count: int
    generation_cost: Decimal
    evaluation_cost: Decimal
    stage2_count: int


@dataclass(frozen=True)
class CostTotals:
    evaluated: int
    judged_count: int
    judge_cost: Decimal
    evaluation_cost: Decimal


async def cost_groups(
    session: AsyncSession, window: TimeRange, group_by: str
) -> tuple[list[CostGroupRow], CostTotals]:
    params = {"start": window.start, "end": window.end, "prompt_version_id": None}
    if group_by == "hour":
        grouped = """
SELECT date_trunc('hour', started_at) AS key, NULL AS label,
       count(*) AS trace_count, coalesce(sum(cost_usd), 0) AS generation_cost,
       coalesce(sum(eval_cost), 0) AS evaluation_cost,
       coalesce(sum(judged_count), 0) AS stage2_count
FROM scored GROUP BY 1 ORDER BY 1
"""
    else:
        grouped = """
SELECT scored.prompt_version_id AS key, v.name AS label,
       count(*) AS trace_count, coalesce(sum(scored.cost_usd), 0) AS generation_cost,
       coalesce(sum(eval_cost), 0) AS evaluation_cost,
       coalesce(sum(judged_count), 0) AS stage2_count
FROM scored LEFT JOIN versions v ON v.id = scored.prompt_version_id
GROUP BY scored.prompt_version_id, v.name
ORDER BY min(scored.started_at)
"""
    rows = (await session.execute(text(_SCORED + grouped), params)).all()
    totals = (
        await session.execute(
            text(
                _SCORED
                + """
SELECT count(*) FILTER (WHERE evaluated) AS evaluated,
       coalesce(sum(judged_count), 0) AS judged_count,
       coalesce(sum(judge_cost), 0) AS judge_cost,
       coalesce(sum(eval_cost), 0) AS evaluation_cost
FROM scored
"""
            ),
            params,
        )
    ).one()
    return [CostGroupRow(**r._mapping) for r in rows], CostTotals(**totals._mapping)


@dataclass(frozen=True)
class WindowRow:
    window_start: datetime
    sample_count: int
    mean_score: Decimal | None
    hallucination_rate: Decimal | None
    drift_score: Decimal | None
    is_drift: bool


async def windows(
    session: AsyncSession,
    window: TimeRange,
    *,
    metric: str,
    detector_name: str,
    window_size_sec: int,
) -> list[WindowRow]:
    rows = await session.execute(
        text(
            """
SELECT window_start, sample_count, mean_score, hallucination_rate, drift_score, is_drift
FROM quality_windows
WHERE metric = :metric AND detector_name = :detector AND window_size_sec = :size
  AND window_start >= :start AND window_start < :end
ORDER BY window_start
"""
        ),
        {
            "metric": metric,
            "detector": detector_name,
            "size": window_size_sec,
            "start": window.start,
            "end": window.end,
        },
    )
    return [WindowRow(**r._mapping) for r in rows]


@dataclass(frozen=True)
class ChangeRow:
    id: int
    kind: str
    source: str
    changed_at: datetime
    from_name: str | None
    to_name: str


async def version_changes(session: AsyncSession, window: TimeRange) -> list[ChangeRow]:
    rows = await session.execute(
        text(
            """
SELECT c.id, c.kind, c.source, c.changed_at, fv.name AS from_name, tv.name AS to_name
FROM version_changes c
JOIN versions tv ON tv.id = c.to_version_id
LEFT JOIN versions fv ON fv.id = c.from_version_id
WHERE c.changed_at >= :start AND c.changed_at < :end
ORDER BY c.changed_at, c.id
"""
        ),
        {"start": window.start, "end": window.end},
    )
    return [ChangeRow(**r._mapping) for r in rows]
