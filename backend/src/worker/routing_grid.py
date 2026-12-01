"""과제 B-2 자체 RAG 응답 기준 2단 라우팅 τ·r 격자 (protocol.md > 과제 B-2, ADR-028).

정답 대용은 같은 응답을 2단계로 전수 채점한 결과다(`evaluations.stage=2`, `label=HALLUCINATED`).
1단계 점수로 τ·r 라우팅을 오프라인으로 다시 돌려, 2단계로 보냈을 응답만 채점했다면의 지표를 낸다.

라우팅 규칙은 워커와 같다(policies.md > 3.2): `score >= τ` → threshold,
나머지 중 비율 r 무작위 표본.
지표 이름·추정식은 `AI-MDL` RAGTruth 1차 분석(`model/src/evaluate/routing_grid.py`)과 맞춰 비교한다.

- stage2_rate: (threshold + sample) / 전체
- cost_saving_calls: 1 − stage2_rate (2단계 1건 비용이 같다고 볼 때)
- cost_saving_usd: 1 − (보낸 응답의 실제 2단계 비용 합 / 전수 채점 비용 합). 1단계 서버 비용 제외
- miss_rate: 전수 채점상 환각 응답 중 2단계로 가지 않은 비율 (8.1-4)
- miss_rate_est: 표본(r)만으로 추정한 누락률과 95% 신뢰구간(Wilson). r=0이면 추정 불가
- miss_rate_est_error: miss_rate_est − miss_rate

데이터 준비 (사용자 실행 — 실제 LLM 비용 발생):
    1. 라우팅 τ=0(`WORKER_ONNX_THRESHOLD=0`)으로 워커를 띄워 모든 응답을 2단계로 보낸다
    2. MS MARCO 질문 집합 트래픽을 보낸 구간을 [from, to)로 기록한다

실행 (backend/ 에서):
    uv run python -m src.worker.routing_grid export --from 2026-12-02T00:00:00Z \
        --to 2026-12-02T03:00:00Z --out rows.jsonl
    uv run python -m src.worker.routing_grid grid --rows rows.jsonl \
        --config ../model/configs/routing/b2_ragtruth.yaml --out metrics.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from statistics import mean, pstdev
from typing import Any

import numpy as np
import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.shared.models.enums import EvalLabel

Z95 = 1.959964
DEFAULT_TAUS = (0.1, 0.3, 0.5, 0.7, 0.9)  # model/configs/routing/b2_ragtruth.yaml과 같은 격자
DEFAULT_RS = (0.0, 0.05, 0.10)
DEFAULT_SEEDS = (42, 43, 44)
METRIC_KEYS = (
    "stage2_rate",
    "cost_saving_calls",
    "cost_saving_usd",
    "miss_rate",
    "miss_rate_est",
    "miss_rate_est_error",
    "threshold_precision",
)


@dataclass(frozen=True)
class GridRow:
    """응답 1건: 1단계 점수, 전수 채점 정답 대용(환각 여부), 그 응답의 2단계 채점 비용."""

    trace_id: str
    score: float
    gold_hallucinated: bool
    stage2_cost_usd: float


@dataclass(frozen=True)
class MissEstimate:
    value: float
    ci_low: float
    ci_high: float


def route(
    scores: np.ndarray, tau: float, r: float, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """(threshold로 보낸 마스크, sample로 보낸 마스크). 임계값 판정이 표본 추첨보다 먼저."""
    by_threshold = scores >= tau
    draw = rng.random(len(scores)) < r
    return by_threshold, ~by_threshold & draw


def miss_rate(gold: np.ndarray, routed: np.ndarray) -> float:
    """전수 채점상 환각 응답 중 2단계로 가지 않은 비율. 환각이 없으면 0."""
    n_hall = int(gold.sum())
    return int((gold & ~routed).sum()) / n_hall if n_hall else 0.0


def _wilson(k: int, m: int) -> tuple[float, float]:
    p = k / m
    denom = 1 + Z95**2 / m
    centre = (p + Z95**2 / (2 * m)) / denom
    half = Z95 * math.sqrt(p * (1 - p) / m + Z95**2 / (4 * m * m)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def estimate_miss_rate(
    gold: np.ndarray, *, by_sample: np.ndarray, routed: np.ndarray
) -> MissEstimate | None:
    """표본(r)으로 2단계에 안 간 응답의 환각 비율 p를 추정해 누락률을 계산한다.

    누락 추정 = p × (보내지 않은 응답 수), 누락률 = 누락 추정 / (찾은 환각 + 누락 추정).
    p의 Wilson 구간을 같은 단조 증가식에 넣어 누락률의 95% 구간을 낸다.
    """
    m = int(by_sample.sum())
    if m == 0:
        return None
    k = int((gold & by_sample).sum())
    not_routed = int((~routed).sum())
    found = int((gold & routed).sum())

    def to_miss(p: float) -> float:
        est_missed = p * not_routed
        total = found + est_missed
        return est_missed / total if total else 0.0

    low, high = _wilson(k, m)
    return MissEstimate(to_miss(k / m), to_miss(low), to_miss(high))


def grid_cell(rows: Sequence[GridRow], tau: float, r: float, seed: int) -> dict[str, Any]:
    """격자 한 칸(τ, r, seed)의 지표."""
    scores = np.array([row.score for row in rows], dtype=float)
    gold = np.array([row.gold_hallucinated for row in rows])
    costs = np.array([row.stage2_cost_usd for row in rows], dtype=float)
    by_threshold, by_sample = route(scores, tau, r, np.random.default_rng(seed))
    routed = by_threshold | by_sample
    n_thr, n_sample = int(by_threshold.sum()), int(by_sample.sum())
    stage2_rate = (n_thr + n_sample) / len(rows)
    total_cost = float(costs.sum())
    actual = miss_rate(gold, routed)
    est = estimate_miss_rate(gold, by_sample=by_sample, routed=routed)
    return {
        "tau": tau,
        "r": r,
        "seed": seed,
        "threshold_count": n_thr,
        "sample_count": n_sample,
        "stage2_rate": stage2_rate,
        "cost_saving_calls": 1 - stage2_rate,
        "cost_saving_usd": 1 - float(costs[routed].sum()) / total_cost if total_cost else None,
        "miss_rate": actual,
        "miss_rate_est": None if est is None else est.value,
        "miss_rate_est_ci": None if est is None else [est.ci_low, est.ci_high],
        "miss_rate_est_error": None if est is None else est.value - actual,
        "threshold_precision": float(gold[by_threshold].mean()) if n_thr else None,
    }


def _summary(values: Sequence[float | None]) -> dict[str, float] | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return {"mean": round(mean(vals), 4), "std": round(pstdev(vals), 4)}


def run_grid(
    rows: Sequence[GridRow], taus: Sequence[float], rs: Sequence[float], seeds: Sequence[int]
) -> dict[str, Any]:
    if not rows:
        raise ValueError("no rows — export 구간에 1·2단계 결과가 모두 있는 응답이 없다")
    cells = []
    for tau in taus:
        for r in rs:
            runs = [grid_cell(rows, tau, r, s) for s in seeds]
            cell: dict[str, Any] = {"tau": tau, "r": r, "seeds": list(seeds)}
            for key in METRIC_KEYS:
                cell[key] = _summary([run[key] for run in runs])
            cell["threshold_count"] = runs[0]["threshold_count"]
            cell["sample_count_mean"] = round(mean(run["sample_count"] for run in runs), 1)
            cells.append(cell)
    return {
        "dataset": "자체 RAG 응답 (MS MARCO 질문)",
        "n": len(rows),
        "n_hallucinated": sum(row.gold_hallucinated for row in rows),
        "full_judge_cost_usd": round(sum(row.stage2_cost_usd for row in rows), 6),
        "assumption": (
            "정답 대용 = 2단계 전수 채점(HALLUCINATED). 비용 절감률은 1단계 서버 비용 제외"
        ),
        "grid": cells,
    }


def _fmt(value: dict[str, float] | None) -> str:
    if value is None:
        return "-"
    m, s = value["mean"], value["std"]
    return f"{m * 100:.1f}%" if s == 0 else f"{m * 100:.1f}% ±{s * 100:.1f}"


def to_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"{report['dataset']} {report['n']}건 (환각 {report['n_hallucinated']}건), "
        f"전수 채점 비용 ${report['full_judge_cost_usd']}, 가정: {report['assumption']}",
        "",
        "| τ | r | 2단계 호출 비율 | 비용 절감률(호출) | 비용 절감률(USD) | 누락률 | 누락률 추정 "
        "| 추정 오차 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c in report["grid"]:
        lines.append(
            f"| {c['tau']} | {c['r']:.0%} | {_fmt(c['stage2_rate'])} "
            f"| {_fmt(c['cost_saving_calls'])} | {_fmt(c['cost_saving_usd'])} "
            f"| {_fmt(c['miss_rate'])} | {_fmt(c['miss_rate_est'])} "
            f"| {_fmt(c['miss_rate_est_error'])} |"
        )
    return "\n".join(lines)


EXPORT_SQL = text(
    """
    SELECT t.trace_id, s1.score AS stage1_score, s2.label AS stage2_label,
           s2.cost_usd AS stage2_cost_usd
    FROM traces t
    JOIN evaluations s1 ON s1.trace_pk = t.id AND s1.stage = 1
    JOIN evaluations s2 ON s2.trace_pk = t.id AND s2.stage = 2
    WHERE t.started_at >= :start AND t.started_at < :end
      AND s1.label IS DISTINCT FROM :unverifiable
      AND s2.label IN (:supported, :hallucinated)
    ORDER BY t.started_at, t.id
    """
)


async def load_rows(
    factory: async_sessionmaker[AsyncSession], start: datetime, end: datetime
) -> list[GridRow]:
    """[start, end) 트레이스 중 1단계와 판정된 2단계(UNVERIFIABLE 제외)가 모두 있는 응답.

    전수 채점 구간을 뽑는 것이 목적이므로 실험 구간을 시간으로 나눠 넘긴다(policies.md > 9.1).
    """
    params = {
        "start": start,
        "end": end,
        "unverifiable": EvalLabel.UNVERIFIABLE.value,
        "supported": EvalLabel.SUPPORTED.value,
        "hallucinated": EvalLabel.HALLUCINATED.value,
    }
    async with factory() as session:
        result = await session.execute(EXPORT_SQL, params)
        return [
            GridRow(
                trace_id=row.trace_id,
                score=float(row.stage1_score),
                gold_hallucinated=row.stage2_label == EvalLabel.HALLUCINATED.value,
                stage2_cost_usd=float(row.stage2_cost_usd),
            )
            for row in result
        ]


def read_rows(path: Path) -> list[GridRow]:
    with path.open(encoding="utf-8") as fh:
        return [GridRow(**json.loads(line)) for line in fh if line.strip()]


def write_rows(rows: Sequence[GridRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(asdict(row)) + "\n")


def _grid_axes(config: Path | None) -> tuple[list[float], list[float], list[int]]:
    if config is None:
        return list(DEFAULT_TAUS), list(DEFAULT_RS), list(DEFAULT_SEEDS)
    doc = yaml.safe_load(config.read_text(encoding="utf-8"))
    return list(doc["grid"]["tau"]), list(doc["grid"]["r"]), list(doc["seeds"])


async def _export(start: datetime, end: datetime) -> list[GridRow]:
    from src.shared.config import get_settings
    from src.shared.db import create_engine

    engine = create_engine(get_settings())
    try:
        return await load_rows(async_sessionmaker(engine, expire_on_commit=False), start, end)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="2단 라우팅 τ·r 격자 (protocol.md > 과제 B-2)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    exp = sub.add_parser("export", help="DB에서 1·2단계 결과를 rows JSONL로")
    exp.add_argument("--from", dest="start", type=datetime.fromisoformat, required=True)
    exp.add_argument("--to", dest="end", type=datetime.fromisoformat, required=True)
    exp.add_argument("--out", type=Path, required=True)
    grid = sub.add_parser("grid", help="rows JSONL로 격자 지표 계산")
    grid.add_argument("--rows", type=Path, required=True)
    grid.add_argument("--config", type=Path)
    grid.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.cmd == "export":
        rows = asyncio.run(_export(args.start, args.end))
        write_rows(rows, args.out)
        print(f"exported {len(rows)} rows → {args.out}")
        return
    taus, rs, seeds = _grid_axes(args.config)
    report = run_grid(read_rows(args.rows), taus, rs, seeds)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    args.out.with_suffix(".md").write_text(to_markdown(report) + "\n", "utf-8")
    print(to_markdown(report))


if __name__ == "__main__":
    main()
