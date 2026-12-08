"""버전 비교 — api.md > 4.4 (모집단·통계 기준은 4.4 비고).

- 모집단: 해당 버전이 연결되고 버전 3종이 모두 연결된 트레이스 중 1단계 결과가 있는 것
  (policies.md > 3.1)
- 점수: 단계별 최신 평가로 만든 품질 점수(2.2 비고와 같은 정의)
- 유의성: 독립 표본 Mann–Whitney U 양측 검정, 각 30건 미만이면 판단하지 않는다
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from scipy.stats import mannwhitneyu
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.errors import ApiError
from src.console.params import TimeRange, make_range, num
from src.console.scoring import ratio
from src.console.versions.repository import get_version
from src.shared.models.enums import EvalLabel

ALPHA = 0.05
MIN_SAMPLES = 30  # policies.md > 3.4 드리프트 판정 최소 표본과 같은 값
# 0.1 간격 10칸, 마지막 칸은 1.0 포함. linspace는 0.3·0.6·0.7 경계에 부동소수 오차가 생겨
# 정확히 그 점수(NUMERIC에서 변환된 값)가 한 칸 아래로 들어간다 — 정수를 10으로 나눠 만든다
HISTOGRAM_BINS = np.arange(11) / 10
TEST_NAME = "mann_whitney_u"

# 비교할 수 있는 버전 종류 → traces 컬럼 (화이트리스트)
VERSION_COLUMNS = {
    "prompt": "prompt_version_id",
    "model": "model_version_id",
    "retrieval": "retrieval_version_id",
}

_SAMPLES = """
WITH t AS (
    SELECT id, cost_usd, latency_ms
    FROM traces
    WHERE {column} = :version_id
      AND prompt_version_id IS NOT NULL
      AND model_version_id IS NOT NULL
      AND retrieval_version_id IS NOT NULL
      AND (CAST(:start AS TIMESTAMPTZ) IS NULL OR started_at >= CAST(:start AS TIMESTAMPTZ))
      AND (CAST(:end AS TIMESTAMPTZ) IS NULL OR started_at < CAST(:end AS TIMESTAMPTZ))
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
    SELECT trace_pk, sum(cost_usd) AS cost
    FROM evaluations WHERE trace_pk IN (SELECT id FROM t) GROUP BY trace_pk
)
SELECT CASE WHEN s2.trace_pk IS NOT NULL THEN s2.score ELSE 1 - s1.score END AS quality,
       coalesce(s2.label, s1.label) AS label,
       t.cost_usd + coalesce(ec.cost, 0) AS cost,
       t.latency_ms
FROM t
JOIN s1 ON s1.trace_pk = t.id
LEFT JOIN s2 ON s2.trace_pk = t.id
LEFT JOIN ec ON ec.trace_pk = t.id
"""


@dataclass(frozen=True)
class Sample:
    quality: list[float]
    hallucinated: int
    costs: list[float]
    latencies: list[int]


async def load_sample(
    session: AsyncSession, kind: str, version_id: int, window: TimeRange | None
) -> Sample:
    rows = await session.execute(
        text(_SAMPLES.format(column=VERSION_COLUMNS[kind])),
        {
            "version_id": version_id,
            "start": window.start if window else None,
            "end": window.end if window else None,
        },
    )
    quality: list[float] = []
    costs: list[float] = []
    latencies: list[int] = []
    hallucinated = 0
    for q, label, cost, latency in rows:
        quality.append(float(q))
        costs.append(float(cost))
        latencies.append(int(latency))
        hallucinated += label == EvalLabel.HALLUCINATED.value
    return Sample(quality, hallucinated, costs, latencies)


def side_body(name: str, s: Sample) -> dict[str, Any]:
    n = len(s.quality)
    scores = np.asarray(s.quality, dtype=float)
    histogram, _ = np.histogram(scores, bins=HISTOGRAM_BINS)
    return {
        "versionName": name,
        "sampleCount": n,
        "meanScore": num(float(scores.mean()), 4) if n else None,
        "stdScore": num(float(scores.std(ddof=1)), 4) if n >= 2 else None,
        "scoreHistogram": [int(c) for c in histogram],
        "hallucinationRate": num(ratio(s.hallucinated, n), 4),
        "avgCostUsd": num(float(np.mean(s.costs))) if n else None,
        "p95LatencyMs": num(float(np.percentile(s.latencies, 95)), 1) if n else None,
    }


def significance(a: list[float], b: list[float]) -> dict[str, Any]:
    if len(a) < MIN_SAMPLES or len(b) < MIN_SAMPLES:
        return {
            "testName": TEST_NAME,
            "pValue": None,
            "isSignificant": False,
            "note": f"표본 부족으로 유의성 판단 불가 (각 {MIN_SAMPLES}건 이상 필요)",
        }
    p = float(mannwhitneyu(a, b, alternative="two-sided").pvalue)
    return {
        "testName": TEST_NAME,
        "pValue": num(p, 6),
        "isSignificant": p < ALPHA,
        "note": f"독립 표본 양측 검정, α={ALPHA}",
    }


async def compare_versions(
    session: AsyncSession,
    kind: str,
    version_id_a: int,
    version_id_b: int,
    window: TimeRange | None,
) -> dict[str, Any]:
    if kind not in VERSION_COLUMNS:
        raise ApiError(
            "INVALID_REQUEST", details=[{"field": "kind", "reason": "prompt·model·retrieval만"}]
        )
    names: list[str] = []
    for vid in (version_id_a, version_id_b):
        version = await get_version(session, vid)
        if version is None or version.kind != kind:
            raise ApiError("VERSION_NOT_FOUND")
        names.append(version.name)
    a = await load_sample(session, kind, version_id_a, window)
    b = await load_sample(session, kind, version_id_b, window)
    return {
        "a": side_body(names[0], a),
        "b": side_body(names[1], b),
        "significance": significance(a.quality, b.quality),
    }


def compare_window(start: datetime | None, end: datetime | None) -> TimeRange | None:
    """`from`·`to`는 둘 다 주거나 둘 다 생략한다."""
    if start is None and end is None:
        return None
    if start is None or end is None:
        raise ApiError("INVALID_TIME_RANGE")
    return make_range(start, end)
