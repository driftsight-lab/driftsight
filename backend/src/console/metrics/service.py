"""대시보드 응답 조립 — api.md > 2.2 · 2.3 · 2.4 (계산식은 각 절 비고)."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.metrics import repository
from src.console.metrics.repository import ChangeRow, CostTotals, SummaryRow, WindowRow
from src.console.params import TimeRange, iso, num
from src.console.scoring import ratio
from src.shared.models.enums import QualityMetric


def summary_body(row: SummaryRow) -> dict[str, Any]:
    generation, evaluation = row.generation_cost, row.evaluation_cost
    return {
        "traceCount": row.trace_count,
        "avgQualityScore": num(row.avg_quality, 4),
        "hallucinationRate": num(ratio(row.hallucinated, row.evaluated), 4),
        "totalCostUsd": num(generation + evaluation),
        "generationCostUsd": num(generation),
        "evaluationCostUsd": num(evaluation),
        "p95LatencyMs": num(row.p95_latency, 1) or 0,
        "stage2Ratio": num(ratio(row.judged, row.evaluated), 4) or 0.0,
    }


_VALUE_COLUMN = {
    QualityMetric.QUALITY_SCORE.value: "mean_score",
    QualityMetric.HALLUCINATION_RATE.value: "hallucination_rate",
    QualityMetric.EMBEDDING_DISTANCE.value: "drift_score",
}


def point_body(row: WindowRow, metric: str) -> dict[str, Any]:
    value: Decimal | None = getattr(row, _VALUE_COLUMN[metric])
    return {
        "windowStart": iso(row.window_start),
        "sampleCount": row.sample_count,
        "value": num(value, 6 if metric == QualityMetric.EMBEDDING_DISTANCE.value else 4),
        "isDrift": row.is_drift,
        # 표본 부족·baseline 부족 창은 drift_score를 비워 둔다(policies.md > 3.4)
        "deferred": row.drift_score is None,
    }


def change_label(change: ChangeRow) -> str:
    if change.from_name is None:
        return f"{change.kind}: {change.to_name}"
    return f"{change.kind}: {change.from_name} → {change.to_name}"


def annotation_body(change: ChangeRow) -> dict[str, Any]:
    return {
        "changedAt": iso(change.changed_at),
        "changeId": change.id,
        "kind": change.kind,
        "source": change.source,
        "label": change_label(change),
    }


def projection(totals: CostTotals) -> tuple[float | None, float | None]:
    """전수 채점 추정 비용과 절감률. 2단계 채점이 0건이면 추정하지 않는다."""
    if totals.judged_count == 0:
        return None, None
    projected = totals.judge_cost / totals.judged_count * totals.evaluated
    if projected <= 0:
        return num(projected), None
    return num(projected), num(1 - totals.evaluation_cost / projected, 4)


def _group_key(key: Any) -> str | None:
    if key is None:
        return None
    if isinstance(key, datetime):
        return iso(key)
    return str(key)


async def get_summary(
    session: AsyncSession, window: TimeRange, prompt_version_id: int | None
) -> dict[str, Any]:
    return summary_body(await repository.summary(session, window, prompt_version_id))


async def get_timeseries(
    session: AsyncSession,
    window: TimeRange,
    *,
    metric: str,
    detector_name: str,
    window_size_sec: int,
) -> dict[str, Any]:
    rows = await repository.windows(
        session,
        window,
        metric=metric,
        detector_name=detector_name,
        window_size_sec=window_size_sec,
    )
    changes = await repository.version_changes(session, window)
    return {
        "points": [point_body(r, metric) for r in rows],
        "annotations": [annotation_body(c) for c in changes],
    }


async def get_cost(session: AsyncSession, window: TimeRange, group_by: str) -> dict[str, Any]:
    groups, totals = await repository.cost_groups(session, window, group_by)
    projected, saving = projection(totals)
    items = []
    for g in groups:
        key = _group_key(g.key)
        items.append(
            {
                "key": key,
                "label": g.label if group_by == "version" else key,
                "traceCount": g.trace_count,
                "generationCostUsd": num(g.generation_cost),
                "evaluationCostUsd": num(g.evaluation_cost),
                "stage2Count": int(g.stage2_count),
            }
        )
    return {"items": items, "projectedFullJudgeCostUsd": projected, "savingRate": saving}
