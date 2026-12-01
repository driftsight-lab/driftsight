"""Drift Monitor 저장 계층 — `quality_windows` 기록과 창 집계 입력 조회 (erd.md > 5.4).

- 창 배분은 `traces.started_at`의 `[start, end)`다(policies.md > 3.4).
- 트레이스마다 단계별 최신 평가 1건을 골라 품질 점수로 바꾼다(api.md 2장과 같은 규칙).
  품질 점수 = stage 2가 있으면 그 값, 없으면 `1 − stage 1`. 1단계가 없는 트레이스는 세지 않는다.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import QualityWindow
from src.shared.models.enums import EvalLabel, IncidentStatus

_SAMPLES = text(
    """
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
       coalesce(s2.label, s1.label) = :hallucinated AS hallucinated
FROM t
JOIN s1 ON s1.trace_pk = t.id
LEFT JOIN s2 ON s2.trace_pk = t.id
ORDER BY t.started_at
"""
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
  AND qw.drift_score IS NOT NULL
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


async def samples(session: AsyncSession, start: datetime, end: datetime) -> list[TraceSample]:
    """`[start, end)`에 시작한 트레이스 중 1단계 검사가 끝난 것의 점수(시작 시각 순)."""
    rows = await session.execute(
        _SAMPLES, {"start": start, "end": end, "hallucinated": EvalLabel.HALLUCINATED.value}
    )
    return [TraceSample(r.started_at, float(r.quality), bool(r.hallucinated)) for r in rows.all()]


async def baseline_windows(
    session: AsyncSession,
    *,
    metric: str,
    detector: str,
    window_sec: int,
    before: datetime,
    limit: int,
) -> list[tuple[datetime, datetime]]:
    """`before` 이전의 정상 판정 창(최근순 최대 `limit`개). policies.md > 3.4 baseline 기준."""
    rows = await session.execute(
        _BASELINE,
        {
            "metric": metric,
            "detector": detector,
            "size": window_sec,
            "before": before,
            "dismissed": IncidentStatus.DISMISSED.value,
            "limit": limit,
        },
    )
    return [(r.window_start, r.window_end) for r in rows.all()]


async def last_recorded_start(
    session: AsyncSession, pairs: list[tuple[str, str]], window_sec: int
) -> datetime | None:
    """판정 쌍 모두가 기록한 마지막 창 시작. 한 쌍이라도 기록이 없으면 `None`."""
    latest: list[datetime] = []
    for metric, detector in pairs:
        value = await session.scalar(
            select(func.max(QualityWindow.window_start)).where(
                QualityWindow.metric == metric,
                QualityWindow.detector_name == detector,
                QualityWindow.window_size_sec == window_sec,
            )
        )
        if value is None:
            return None
        latest.append(value)
    return min(latest) if latest else None


async def insert_window(session: AsyncSession, record: WindowRecord) -> int | None:
    """1행을 넣고 id를 돌려준다. 같은 창이 이미 있으면(`uq_quality_windows`) `None`."""
    stmt = (
        insert(QualityWindow)
        .values(**record.__dict__)
        .on_conflict_do_nothing(constraint="uq_quality_windows")
        .returning(QualityWindow.id)
    )
    return await session.scalar(stmt)
