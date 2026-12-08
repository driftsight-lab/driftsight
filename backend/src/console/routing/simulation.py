"""라우팅 정책 시뮬레이션 계산 — api.md > 6.2 계산식.

과거 1·2단계 결과만으로 τ·r 격자의 2단계 건수·비용·절감률·누락률을 다시 계산한다.
LLM을 다시 호출하지 않는다. 누락률은 `routedReason='sample'` 표본 기반 추정이다.
"""

from collections.abc import Sequence
from typing import Any

from src.console.routing.repository import SimRow

NOTE = (
    "과거 1·2단계 결과 재계산. 표본 추첨은 기댓값이고 비용은 2단계 평균 비용 기준. "
    "누락률은 점수 구간마다 2단계를 받은 결과가 그 구간을 대표한다고 가정한 표본 추정이다."
)


def _rate(rows: Sequence[SimRow]) -> float | None:
    labeled = [r.hallucinated for r in rows if r.hallucinated is not None]
    if not labeled:
        return None
    return sum(labeled) / len(labeled)


def simulate_cell(rows: Sequence[SimRow], tau: float, r: float, mean_cost: float | None) -> dict:
    n = len(rows)
    high = [row for row in rows if row.score >= tau]
    low = [row for row in rows if row.score < tau]
    stage2 = len(high) + r * len(low)

    p_low = _rate([row for row in low if row.judged and row.by_sample])
    p_high = _rate([row for row in high if row.judged]) or 0.0
    miss: float | None = None
    if p_low is not None:
        h_low = p_low * len(low)
        h_high = p_high * len(high)
        total = h_low + h_high
        miss = (1 - r) * h_low / total if total else 0.0

    return {
        "threshold": tau,
        "sampleRate": r,
        "stage2Count": round(stage2, 1),
        "estimatedCostUsd": None if mean_cost is None else round(stage2 * mean_cost, 6),
        "missRate": None if miss is None else round(miss, 4),
        "savingRate": round(1 - stage2 / n, 4),
    }


def simulate(
    rows: Sequence[SimRow], thresholds: Sequence[float], sample_rates: Sequence[float]
) -> dict[str, Any]:
    costs = [float(row.stage2_cost) for row in rows if row.judged and row.stage2_cost is not None]
    mean_cost = sum(costs) / len(costs) if costs else None
    grid = []
    if rows:
        grid = [simulate_cell(rows, t, r, mean_cost) for t in thresholds for r in sample_rates]
    return {
        "grid": grid,
        # 계산식의 N — 화면이 반올림된 stage2Count·savingRate에서 역산하지 않게 그대로 준다
        "traceCount": len(rows),
        "baseline": {
            "fullJudgeCostUsd": None if mean_cost is None else round(len(rows) * mean_cost, 6)
        },
        "note": NOTE,
    }
