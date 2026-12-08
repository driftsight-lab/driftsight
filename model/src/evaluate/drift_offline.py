"""과제 C 품질 저하 탐지 — 드리프트 판정 3방식 × 시간 창 오프라인 재판정 (이슈 #145).

`drift_export`가 내린 덤프만 읽는 순수 계산이다(DB 접근 없음).

절차 (docs/experiments/protocol.md > 과제 C):
1. 표본: 트레이스마다 단계별 최신 평가 1건. 품질 점수 = stage 2가 있으면 그 값, 없으면
   `1 − stage 1`. 최종 라벨 = stage 2 라벨(없으면 stage 1). 1단계가 없는 트레이스는 세지 않는다
   (Drift Monitor `repository._SAMPLES`와 같은 규칙, policies.md > 3.4).
2. 창: `traces.started_at` 기준. 5분·15분 시간 창(UTC epoch 정렬, `[start, end)`)과 150건 창.
3. baseline: 판정 창 이전의 정상 창 60분 분량(5분 12개 / 15분 4개 / 150건 12개). 회차 직전
   준비 트래픽을 포함한다. 표본 30건 이상이고 저하가 아닌 창만 넣고, 저하 판정 창부터 정상 창
   2개가 연속될 때까지(인시던트 구간)는 뺀다(policies.md > 3.4 baseline 구간 선택 기준).
4. 임계값 보정: fixed_threshold·embedding_distance는 정상 창 `drift_score`의 분위수로 정한다.
   ks_test는 α 고정이라 보정하지 않는다. 대조 회차 수에 따라 보정·평가 분할을 바꾼다:
   10회 이상 → 5회 보정 / 나머지 평가 (protocol 기준), 2~9회 → 앞 절반(올림) 보정,
   1회 → 앞 45분 보정 / 뒤 평가, 0회 → 시나리오 회차의 주입 전 구간으로 회차 단위 교차 보정.
5. 저하 확인: 주입 전 30분 vs 주입 후 60분 환각 비율, 단측 두 비율 차이 검정(α=0.05) + 2%p 이상.
   2단계 전수 채점이 아니면 최종 라벨로 대신 계산하고 한계로 표시한다.
6. 지표: 탐지율, 탐지 지연(첫 드리프트 판정 창의 끝 − 정답 `applied_at`, 분), 오탐 횟수와
   정상 1시간당 환산(분모는 판정 보류 창을 뺀 정상 창 시간), 저하 시작 추정 오차(첫 드리프트
   판정 창의 시작 − `applied_at`), `judge()` 1회 시간(로컬 참고값). 회차별로 주입 후 첫 판정
   창의 baseline이 주입 전 창만으로 찼는지(`baseline_ready`)를 표시한다.
7. 자원: 전체 실행 시간(`perf_counter`)과 최대 메모리(`tracemalloc`, 파이썬 할당만)를 기록한다.

결과: `{results_root}/{YYYYMMDD}-drift-offline-{실험명}-s{첫시드}-{끝시드}/`에
`metrics.json`·`config.yaml`·`env.txt`, 창별 예측은 `{predictions_root}/{같은 이름}/predictions.jsonl`.

재현 명령 (model/ 에서, drift_export 실행 후):
    uv run python -m src.evaluate.drift_offline --config configs/drift/c_offline.yaml
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import subprocess
import sys
import time
import tracemalloc
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from statistics import fmean, median
from typing import Any

import numpy as np
import yaml
from scipy.stats import norm

from src.drift.embedding_distance import MAX_DISTANCE, EmbeddingDistanceDetector
from src.drift.fixed_threshold import FixedThresholdDetector
from src.drift.ks_test import KsTestDetector
from src.drift.types import MIN_SAMPLES, DriftDetector, DriftInputError, DriftVerdict, WindowStats

HALLUCINATED = "HALLUCINATED"
# 보정용 1회차: 임계값을 판정이 나올 수 없는 최댓값으로 두고 drift_score만 모은다
NEVER = {"fixed_threshold": 1.0, "embedding_distance": MAX_DISTANCE}
THRESHOLD_RANGE = {"fixed_threshold": (0.0, 1.0), "embedding_distance": (0.0, MAX_DISTANCE)}

DEFINITIONS = {
    "detection_rate": "저하가 확인된 시나리오 회차 중 주입 이후(창 끝 > applied_at) 한 번이라도 "
    "드리프트로 판정된 회차 비율",
    "detection_delay_min": "첫 드리프트 판정 창의 끝 시각 − 정답 injection_events.applied_at (분). "
    "protocol.md > 과제 C 정의. erd.md > incidents의 detected_at − applied_at과 달리 정착 지연이 "
    "들어가지 않는다",
    "start_error_min": "첫 드리프트 판정 창의 시작 시각 − 정답 applied_at (분)",
    "false_positives": "정상 구간(평가용 대조 창 + 시나리오 회차의 창 끝 <= applied_at 창)에서 "
    "드리프트로 판정된 창 수",
    "fp_per_hour": "오탐 횟수 / 정상 구간 중 판정이 내려진(보류가 아닌) 창 길이 합(시간). "
    "보류 창은 분모에서 빼고 normal_windows_deferred로 따로 보고한다(policies.md > 9.2)",
    "baseline_ready": "per_run: 주입 후 첫 판정 창(창 끝 > applied_at, 보류 아님)의 baseline이 "
    "창 끝 <= applied_at인 정상 창만으로 min_baseline(baseline_windows)을 채웠는지. "
    "baseline_pre_injection_windows는 그 baseline 중 주입 전 창 수. 판정된 주입 후 창이 없으면 "
    "주입 후 첫 창 기준",
    "judge_ms": "judge() 1회 벽시계 시간(ms, 판정이 내려진 호출만). 로컬 참고값",
    "resources": "elapsed_sec = 덤프 읽기부터 지표 계산까지 time.perf_counter 벽시계 시간(초), "
    "peak_traced_mib = 같은 구간 tracemalloc 최대 추적 메모리(MiB)",
}


# ---------- 입력 ----------


@dataclass(frozen=True)
class Sample:
    trace_pk: int
    started_at: datetime
    run_id: str | None  # traces.injection_run_id (준비 트래픽은 None)
    quality: float
    hallucinated: bool
    has_stage2: bool
    embedding: Sequence[float] | None = None


@dataclass(frozen=True)
class Run:
    id: str
    scenario_id: str
    seed: int
    started_at: datetime
    ended_at: datetime
    injected_at: datetime | None  # 정답(is_decoy=false) 주입의 applied_at. 대조는 None

    @property
    def is_control(self) -> bool:
        return self.injected_at is None


def parse_ts(value: str) -> datetime:
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is None:
        raise ValueError(f"timestamp must be timezone-aware: {value}")
    return ts.astimezone(UTC)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build_samples(
    traces: Iterable[dict[str, Any]],
    evaluations: Iterable[dict[str, Any]],
    embeddings: dict[int, Sequence[float]] | None = None,
) -> list[Sample]:
    """트레이스마다 단계별 최신 평가 1건으로 표본을 만든다(시작 시각 순)."""
    latest: dict[tuple[int, int], dict[str, Any]] = {}
    for e in evaluations:
        key = (int(e["trace_pk"]), int(e["stage"]))
        rank = (e["created_at"], int(e["id"]))
        if key not in latest or rank > (latest[key]["created_at"], int(latest[key]["id"])):
            latest[key] = e
    embeddings = embeddings or {}
    samples = []
    for t in traces:
        pk = int(t["id"])
        s1, s2 = latest.get((pk, 1)), latest.get((pk, 2))
        if s1 is None:
            continue  # 1단계 검사가 끝나지 않은 트레이스는 세지 않는다
        quality = float(s2["score"]) if s2 is not None else 1.0 - float(s1["score"])
        label = s2["label"] if s2 is not None and s2["label"] is not None else s1["label"]
        samples.append(
            Sample(
                trace_pk=pk,
                started_at=parse_ts(t["started_at"]),
                run_id=t.get("injection_run_id"),
                quality=quality,
                hallucinated=label == HALLUCINATED,
                has_stage2=s2 is not None,
                embedding=embeddings.get(pk),
            )
        )
    samples.sort(key=lambda s: (s.started_at, s.trace_pk))
    return samples


def prepare_runs(
    runs: Iterable[dict[str, Any]], events: Iterable[dict[str, Any]], control_scenario: str
) -> tuple[list[Run], list[dict[str, Any]]]:
    """지표에 쓸 회차와 제외한 회차(사유). `applied_at`이 빈 이벤트가 있으면 제외한다."""
    by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        by_run[str(e["run_id"])].append(e)
    kept, excluded = [], []
    for r in runs:
        rid = str(r["id"])
        info = {"run_id": rid, "scenario_id": r["scenario_id"], "seed": r["seed"]}
        if r.get("mode") != "experiment" or r.get("status") != "COMPLETED":
            excluded.append({**info, "reason": "mode/status"})
            continue
        if r.get("ended_at") is None:
            excluded.append({**info, "reason": "ended_at missing"})
            continue
        evs = by_run.get(rid, [])
        if any(e["applied_at"] is None for e in evs):
            excluded.append({**info, "reason": "applied_at missing (ABORTED 규칙)"})
            continue
        correct = sorted(parse_ts(e["applied_at"]) for e in evs if not e["is_decoy"])
        is_control = r["scenario_id"] == control_scenario
        if not is_control and not correct:
            excluded.append({**info, "reason": "정답 주입 이벤트 없음"})
            continue
        kept.append(
            Run(
                id=rid,
                scenario_id=r["scenario_id"],
                seed=int(r["seed"]),
                started_at=parse_ts(r["started_at"]),
                ended_at=parse_ts(r["ended_at"]),
                injected_at=None if is_control else correct[0],
            )
        )
    kept.sort(key=lambda x: (x.scenario_id, x.seed, x.started_at))
    return kept, excluded


def run_samples(run: Run, samples: Sequence[Sample], warmup: timedelta) -> list[Sample]:
    """회차 트레이스 + 회차 직전 준비 트래픽(`injection_run_id`가 NULL)."""
    lo = run.started_at - warmup
    return [
        s
        for s in samples
        if s.run_id == run.id or (s.run_id is None and lo <= s.started_at < run.started_at)
    ]


# ---------- 창 ----------


@dataclass(frozen=True)
class WindowSpec:
    name: str
    kind: str  # "time" | "count"
    size: int  # 초 또는 건수
    baseline_windows: int


@dataclass
class Win:
    start: datetime
    end: datetime
    samples: list[Sample]
    _stats: WindowStats | None = field(default=None, repr=False)

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600

    def stats(self) -> WindowStats:
        if self._stats is None:
            n = len(self.samples)
            self._stats = {
                "window_start": self.start.isoformat(),
                "window_end": self.end.isoformat(),
                "sample_count": n,
                "scores": [s.quality for s in self.samples],
                "hallucination_rate": sum(s.hallucinated for s in self.samples) / n if n else 0.0,
                "embeddings": [
                    list(map(float, s.embedding)) for s in self.samples if s.embedding is not None
                ],
            }
        return self._stats


def floor_time(ts: datetime, size_sec: int) -> datetime:
    epoch = math.floor(ts.timestamp())
    return datetime.fromtimestamp(epoch - epoch % size_sec, UTC)


def time_windows(
    samples: Sequence[Sample], size_sec: int, range_start: datetime, range_end: datetime
) -> list[Win]:
    """UTC epoch 정렬 `[start, end)` 창. 창 끝 시각의 표본은 다음 창에 넣는다."""
    step = timedelta(seconds=size_sec)
    windows: list[Win] = []
    start = floor_time(range_start, size_sec)
    while start < range_end:
        windows.append(Win(start, start + step, []))
        start += step
    if not windows:
        return windows
    first = windows[0].start
    for s in samples:
        i = int((s.started_at - first).total_seconds() // size_sec)
        if 0 <= i < len(windows):
            windows[i].samples.append(s)
    return windows


def count_windows(samples: Sequence[Sample], size: int) -> list[Win]:
    """시작 시각 순 `size`건씩. 창 끝 = 마지막 표본 시각(창이 다 차는 시점). 남는 꼬리도 창 1개."""
    windows = []
    for i in range(0, len(samples), size):
        chunk = list(samples[i : i + size])
        windows.append(Win(chunk[0].started_at, chunk[-1].started_at, chunk))
    return windows


def make_windows(run: Run, samples: Sequence[Sample], spec: WindowSpec) -> list[Win]:
    if spec.kind == "count":
        return count_windows(samples, spec.size)
    start = min([run.started_at, *(s.started_at for s in samples[:1])])
    return time_windows(samples, spec.size, start, run.ended_at)


# ---------- 판정 ----------


@dataclass(frozen=True)
class Method:
    detector: str
    metric: str
    primary: bool

    @property
    def key(self) -> str:
        return f"{self.detector}:{self.metric}"

    @property
    def calibrated(self) -> bool:
        return self.detector != "ks_test"

    def build(self, min_baseline: int) -> DriftDetector:
        if self.detector == "fixed_threshold":
            return FixedThresholdDetector(self.metric, min_baseline=min_baseline)
        if self.detector == "ks_test":
            return KsTestDetector(self.metric, min_baseline=min_baseline)
        if self.detector == "embedding_distance":
            return EmbeddingDistanceDetector(min_baseline=min_baseline)
        raise ValueError(f"unknown detector {self.detector!r}")


@dataclass(frozen=True)
class Judged:
    verdict: DriftVerdict
    elapsed_ms: float | None  # 판정이 내려진 호출만
    baseline_idx: tuple[int, ...] = ()  # 이 창 판정에 넘긴 baseline 창 번호


def judge_series(
    windows: Sequence[Win], detector: DriftDetector, config: dict[str, float], baseline_n: int
) -> list[Judged]:
    """창을 시간 순으로 판정한다. baseline은 policies.md > 3.4 규칙으로 앞 창에서 고른다."""
    eligible: list[int] = []
    in_incident, normal_streak = False, 0
    out: list[Judged] = []
    for i, win in enumerate(windows):
        current = win.stats()
        baseline_idx = tuple(eligible[-baseline_n:])
        baseline = [windows[j].stats() for j in baseline_idx]
        started = time.perf_counter()
        try:
            verdict = detector.judge(current, baseline, config)
        except DriftInputError as exc:  # Monitor처럼 그 창만 건너뛴다(보류로 기록)
            verdict = {"is_drift": False, "drift_score": None, "deferred": True, "detail": str(exc)}
        elapsed = (time.perf_counter() - started) * 1000
        if verdict["deferred"] or verdict["drift_score"] is None:
            verdict = {**verdict, "is_drift": False, "drift_score": None, "deferred": True}
        out.append(Judged(verdict, None if verdict["deferred"] else elapsed, baseline_idx))

        if verdict["is_drift"]:
            in_incident, normal_streak = True, 0
        elif in_incident:
            # 판정된 정상 창 2개가 연속되면 종료. 사이에 보류 창이 끼면 연속으로 보지 않는다
            normal_streak = 0 if verdict["deferred"] else normal_streak + 1
            if normal_streak >= 2:
                in_incident, normal_streak = False, 0
        elif current["sample_count"] >= MIN_SAMPLES:
            eligible.append(i)
    return out


def baseline_readiness(
    windows: Sequence[Win], judged: Sequence[Judged], injected_at: datetime, baseline_n: int
) -> dict[str, Any]:
    """주입 후 첫 판정 창의 baseline이 주입 전 정상 창만으로 baseline_n개를 채웠는지.

    준비 트래픽이 모자라면 주입 후 창이 baseline에 섞인다. 판정된 주입 후 창이 없으면 주입 후
    첫 창의 baseline을 본다. 주입 후 창이 아예 없으면 준비되지 않은 것으로 둔다.
    """
    post = [i for i, w in enumerate(windows) if w.end > injected_at]
    first = next((i for i in post if not judged[i].verdict["deferred"]), post[0] if post else None)
    pre = 0
    if first is not None:
        pre = sum(windows[j].end <= injected_at for j in judged[first].baseline_idx)
    return {"baseline_ready": pre >= baseline_n, "baseline_pre_injection_windows": pre}


# ---------- 보정 ----------


def quantile_threshold(values: Sequence[float], q: float, lo: float, hi: float) -> dict[str, Any]:
    """정상 창 drift_score의 분위수. 표본이 1/(1−q)보다 적으면 최댓값(`extrapolated`)."""
    n = len(values)
    if n == 0:
        return {"value": None, "n_windows": 0, "extrapolated": False, "clamped": False}
    extrapolated = n * (1 - q) < 1 - 1e-9
    raw = max(values) if extrapolated else float(np.quantile(values, q))
    value = min(hi, max(lo, raw))
    return {
        "value": value,
        "n_windows": n,
        "extrapolated": extrapolated,
        "clamped": value != raw,
    }


@dataclass
class Plan:
    mode: str  # split_runs | split_time | leave_one_run_out
    calibration_run_ids: set[str]
    eval_controls: list[Run]
    split_at: dict[str, datetime]  # split_time: 대조 회차 → 보정/평가 경계
    flags: list[str]
    protocol_compliant: bool


def plan_calibration(runs: Sequence[Run], cfg: dict[str, Any]) -> Plan:
    controls = sorted((r for r in runs if r.is_control), key=lambda r: (r.seed, r.started_at))
    scenarios = [r for r in runs if not r.is_control]
    per_scenario = Counter(r.scenario_id for r in scenarios)
    compliant = len(controls) >= cfg["control_runs"] and all(
        per_scenario.get(s, 0) >= cfg["runs_per_scenario"] for s in cfg["scenarios"]
    )
    flags: list[str] = []
    if not compliant:
        flags.append("underpowered")  # 시나리오 또는 대조 회차가 protocol 기준보다 적다
    if not controls:
        flags.append("no_control")

    n = len(controls)
    if n >= 2:
        k = cfg["calibration_control_runs"] if n >= cfg["control_runs"] else math.ceil(n / 2)
        calib = controls[:k]
        return Plan("split_runs", {r.id for r in calib}, controls[k:], {}, flags, compliant)
    if n == 1:
        run = controls[0]
        split = run.started_at + timedelta(minutes=cfg["single_control_split_minutes"])
        flags.append("single_control_time_split")
        return Plan("split_time", set(), [run], {run.id: split}, flags, compliant)
    if len(scenarios) <= 1:
        flags.append("in_sample")
    return Plan("leave_one_run_out", set(), [], {}, flags, compliant)


def calibration_windows(run: Run, windows: Sequence[Win], plan: Plan) -> list[int]:
    """이 회차에서 임계값 보정에 쓰는 정상 창 번호."""
    if run.is_control:
        if plan.mode == "split_runs":
            return list(range(len(windows))) if run.id in plan.calibration_run_ids else []
        if plan.mode == "split_time":
            split = plan.split_at[run.id]
            return [i for i, w in enumerate(windows) if w.end <= split]
        return []
    if plan.mode == "leave_one_run_out":
        assert run.injected_at is not None
        return [i for i, w in enumerate(windows) if w.end <= run.injected_at]
    return []


def normal_eval_windows(run: Run, windows: Sequence[Win], plan: Plan) -> list[int]:
    """오탐을 세는 정상 창 번호."""
    if run.is_control:
        if plan.mode == "split_time":
            split = plan.split_at[run.id]
            return [i for i, w in enumerate(windows) if w.start >= split]
        return list(range(len(windows))) if run in plan.eval_controls else []
    assert run.injected_at is not None
    return [i for i, w in enumerate(windows) if w.end <= run.injected_at]


# ---------- 저하 확인 ----------


def two_proportion_greater(x1: int, n1: int, x2: int, n2: int) -> float:
    """H1: p2 > p1 단측 두 비율 차이 검정(합동 분산 z)의 p-value."""
    pooled = (x1 + x2) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    diff = x2 / n2 - x1 / n1
    if se == 0:
        return 0.0 if diff > 0 else 1.0
    return float(norm.sf(diff / se))


def degradation(
    runs: Sequence[Run], samples_by_run: dict[str, list[Sample]], cfg: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """시나리오별 주입 전·후 환각 비율 비교(회차 합산). 회차 트레이스만 쓴다."""
    d = cfg["degradation"]
    pre_w, post_w = timedelta(minutes=d["pre_minutes"]), timedelta(minutes=d["post_minutes"])
    out: dict[str, dict[str, Any]] = {}
    by_scenario: dict[str, list[Run]] = defaultdict(list)
    for r in runs:
        if not r.is_control:
            by_scenario[r.scenario_id].append(r)
    for scenario, group in sorted(by_scenario.items()):
        pre: list[Sample] = []
        post: list[Sample] = []
        for r in group:
            assert r.injected_at is not None
            t = r.injected_at
            own = [s for s in samples_by_run[r.id] if s.run_id == r.id]
            pre += [s for s in own if t - pre_w <= s.started_at < t]
            post += [s for s in own if t <= s.started_at < t + post_w]
        n1, n2 = len(pre), len(post)
        stage2_full = bool(pre or post) and all(s.has_stage2 for s in pre + post)
        entry: dict[str, Any] = {
            "runs": len(group),
            "pre_n": n1,
            "post_n": n2,
            "label_source": "stage2_full" if stage2_full else "final_label",
        }
        if n1 == 0 or n2 == 0:
            out[scenario] = {**entry, "confirmed": False, "status": "insufficient_samples"}
            continue
        x1, x2 = sum(s.hallucinated for s in pre), sum(s.hallucinated for s in post)
        p = two_proportion_greater(x1, n1, x2, n2)
        increase = x2 / n2 - x1 / n1
        confirmed = p < d["alpha"] and increase >= d["min_increase"] - 1e-12
        out[scenario] = {
            **entry,
            "pre_rate": round(x1 / n1, 4),
            "post_rate": round(x2 / n2, 4),
            "increase": round(increase, 4),
            "p_value": p,
            "confirmed": confirmed,
            "status": "confirmed" if confirmed else "not_confirmed",
        }
    return out


# ---------- 평가 ----------


def _summary(values: Sequence[float]) -> dict[str, Any] | None:
    if not values:
        return None
    return {
        "n": len(values),
        "mean": round(fmean(values), 3),
        "median": round(median(values), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


def _minutes(delta: timedelta) -> float:
    return delta.total_seconds() / 60


def sensitivities(method: Method, cfg: dict[str, Any]) -> list[tuple[str, float]]:
    s = cfg["sensitivity"]
    if method.calibrated:
        return [("quantile", float(q)) for q in s["quantiles"]]
    return [("alpha", float(a)) for a in s["alphas"]]


def evaluate(
    runs: Sequence[Run], samples: Sequence[Sample], cfg: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(metrics, 창별 예측 행)."""
    if not runs:
        raise ValueError("지표를 계산할 회차가 없음 (mode=experiment, status=COMPLETED)")
    warmup = timedelta(minutes=cfg["warmup_minutes"])
    specs = [WindowSpec(name, **spec) for name, spec in cfg["windows"].items()]
    methods = [Method(**m) for m in cfg["methods"]]
    plan = plan_calibration(runs, cfg)
    samples_by_run = {r.id: run_samples(r, samples, warmup) for r in runs}
    degr = degradation(runs, samples_by_run, cfg)
    windows = {
        (r.id, sp.name): make_windows(r, samples_by_run[r.id], sp) for r in runs for sp in specs
    }

    # 1) 보정: 판정이 나올 수 없는 임계값으로 drift_score를 모은다 (회차 id, 값)
    calib_values: dict[tuple[str, str], list[tuple[str, float]]] = defaultdict(list)
    for m in methods:
        if not m.calibrated:
            continue
        for sp in specs:
            for r in runs:
                wins = windows[(r.id, sp.name)]
                idx = calibration_windows(r, wins, plan)
                if not idx:
                    continue
                det = m.build(sp.baseline_windows)
                judged = judge_series(
                    wins, det, {"threshold": NEVER[m.detector]}, sp.baseline_windows
                )
                for i in idx:
                    score = judged[i].verdict["drift_score"]
                    if score is not None:
                        calib_values[(m.key, sp.name)].append((r.id, score))

    def thresholds_for(m: Method, sp: WindowSpec, q: float, run: Run) -> dict[str, Any]:
        values = calib_values[(m.key, sp.name)]
        if plan.mode == "leave_one_run_out" and "in_sample" not in plan.flags:
            values = [v for v in values if v[0] != run.id]
        lo, hi = THRESHOLD_RANGE[m.detector]
        return quantile_threshold([v for _, v in values], q, lo, hi)

    thresholds_report: dict[str, Any] = {}
    for m in methods:
        if not m.calibrated:
            continue
        for sp in specs:
            for _, q in sensitivities(m, cfg):
                values = [v for _, v in calib_values[(m.key, sp.name)]]
                lo, hi = THRESHOLD_RANGE[m.detector]
                thresholds_report.setdefault(m.key, {}).setdefault(sp.name, {})[str(q)] = (
                    quantile_threshold(values, q, lo, hi)
                )

    # 2) 평가
    eval_runs = [r for r in runs if not r.is_control] + [
        r for r in runs if r.is_control and (r in plan.eval_controls)
    ]
    results: list[dict[str, Any]] = []
    predictions: list[dict[str, Any]] = []
    timing: dict[tuple[str, str], list[float]] = defaultdict(list)
    for m in methods:
        for sp in specs:
            for kind, level in sensitivities(m, cfg):
                fp = judged_normal = normal_windows = deferred_normal = 0
                normal_hours = judged_hours = 0.0
                per_run: list[dict[str, Any]] = []
                thr_values: list[float] = []
                not_evaluable: list[str] = []
                for r in eval_runs:
                    wins = windows[(r.id, sp.name)]
                    if m.calibrated:
                        thr = thresholds_for(m, sp, level, r)
                        if thr["value"] is None:
                            not_evaluable.append(r.id)
                            continue
                        config = {"threshold": thr["value"]}
                        thr_values.append(thr["value"])
                    else:
                        config = {"alpha": level}
                    judged = judge_series(
                        wins, m.build(sp.baseline_windows), config, sp.baseline_windows
                    )
                    timing[(m.key, sp.name)] += [j.elapsed_ms for j in judged if j.elapsed_ms]
                    normal_idx = set(normal_eval_windows(r, wins, plan))
                    for i in normal_idx:
                        v = judged[i].verdict
                        normal_windows += 1
                        normal_hours += wins[i].hours
                        if v["deferred"]:
                            deferred_normal += 1
                        else:
                            judged_normal += 1
                            judged_hours += wins[i].hours
                            fp += v["is_drift"]
                    first = None
                    if r.injected_at is not None:
                        first = next(
                            (
                                i
                                for i, j in enumerate(judged)
                                if j.verdict["is_drift"] and wins[i].end > r.injected_at
                            ),
                            None,
                        )
                        per_run.append(
                            {
                                "run_id": r.id,
                                "scenario_id": r.scenario_id,
                                "seed": r.seed,
                                "detected": first is not None,
                                "delay_min": None
                                if first is None
                                else _minutes(wins[first].end - r.injected_at),
                                "start_error_min": None
                                if first is None
                                else _minutes(wins[first].start - r.injected_at),
                                **baseline_readiness(
                                    wins, judged, r.injected_at, sp.baseline_windows
                                ),
                            }
                        )
                    for i, (w, j) in enumerate(zip(wins, judged, strict=True)):
                        predictions.append(
                            {
                                "run_id": r.id,
                                "scenario_id": r.scenario_id,
                                "seed": r.seed,
                                "method": m.key,
                                "window": sp.name,
                                kind: level,
                                "threshold": config.get("threshold"),
                                "window_start": w.start.isoformat(),
                                "window_end": w.end.isoformat(),
                                "sample_count": len(w.samples),
                                "drift_score": j.verdict["drift_score"],
                                "is_drift": j.verdict["is_drift"],
                                "deferred": j.verdict["deferred"],
                                "segment": _segment(r, w, i in normal_idx),
                                "first_detection": i == first,
                            }
                        )
                results.append(
                    _result(
                        m,
                        sp,
                        kind,
                        level,
                        per_run,
                        degr,
                        fp,
                        judged_normal,
                        deferred_normal,
                        normal_windows,
                        normal_hours,
                        judged_hours,
                        thr_values,
                        not_evaluable,
                    )
                )

    seeds = sorted({r.seed for r in runs})
    by_scenario = Counter(r.scenario_id for r in runs)
    label_sources = {v["label_source"] for v in degr.values()}
    limitations = []
    if label_sources != {"stage2_full"} and degr:
        limitations.append(
            "저하 확인: 2단계 전수 채점이 아니어서 최종 라벨(2단계가 있으면 2단계, 없으면 1단계)로 "
            "환각 비율을 계산했다"
        )
    limitations.append("판정 시간은 로컬 참고값이다. 최종 보고는 Vultr vhp-4c-8gb 측정값만 쓴다")
    if any(
        t["extrapolated"]
        for d in thresholds_report.values()
        for s in d.values()
        for t in s.values()
    ):
        limitations.append("보정 창 수가 1/(1−분위수)보다 적은 조합은 최댓값을 임계값으로 썼다")
    metrics = {
        "task": "C",
        "experiment": cfg["experiment"],
        "seeds": seeds,
        "definitions": DEFINITIONS,
        "status": {
            "protocol_compliant": plan.protocol_compliant,
            "flags": plan.flags,
            "calibration_mode": plan.mode,
        },
        "data": {
            "runs_by_scenario": dict(sorted(by_scenario.items())),
            "control_runs": sum(r.is_control for r in runs),
            "calibration_control_seeds": sorted(
                r.seed for r in runs if r.id in plan.calibration_run_ids
            ),
            "eval_control_seeds": sorted(r.seed for r in plan.eval_controls),
            "samples": sum(len(v) for v in samples_by_run.values()),
            "samples_with_embedding": sum(
                s.embedding is not None for v in samples_by_run.values() for s in v
            ),
        },
        "degradation": degr,
        "calibration": {"mode": plan.mode, "thresholds": thresholds_report},
        "results": results,
        "judge_ms": {f"{k[0]}|{k[1]}": _timing(v) for k, v in sorted(timing.items())},
        "limitations": limitations,
    }
    return metrics, predictions


def _segment(run: Run, win: Win, normal: bool) -> str:
    if run.is_control:
        return "control_eval" if normal else "control_calibration"
    assert run.injected_at is not None
    if win.end <= run.injected_at:
        return "pre"
    return "post" if win.start >= run.injected_at else "straddle"


def _timing(values: Sequence[float]) -> dict[str, Any] | None:
    if not values:
        return None
    return {
        "n": len(values),
        "median": round(float(np.median(values)), 3),
        "p95": round(float(np.percentile(values, 95)), 3),
    }


def _result(
    m: Method,
    sp: WindowSpec,
    kind: str,
    level: float,
    per_run: list[dict[str, Any]],
    degr: dict[str, dict[str, Any]],
    fp: int,
    judged_normal: int,
    deferred_normal: int,
    normal_windows: int,
    normal_hours: float,
    judged_hours: float,
    thr_values: list[float],
    not_evaluable: list[str],
) -> dict[str, Any]:
    confirmed = [r for r in per_run if degr.get(r["scenario_id"], {}).get("confirmed")]
    detected = [r for r in confirmed if r["detected"]]
    by_scenario: dict[str, Any] = {}
    for scenario in sorted({r["scenario_id"] for r in per_run}):
        rows = [r for r in per_run if r["scenario_id"] == scenario]
        hits = [r for r in rows if r["detected"]]
        by_scenario[scenario] = {
            "degradation_confirmed": bool(degr.get(scenario, {}).get("confirmed")),
            "runs": len(rows),
            "detected": len(hits),
            "detection_rate": round(len(hits) / len(rows), 4) if rows else None,
            "delay_min": _summary([r["delay_min"] for r in hits]),
        }
    return {
        "method": m.key,
        "detector": m.detector,
        "metric": m.metric,
        "primary": m.primary,
        "window": sp.name,
        "sensitivity": {kind: level},
        "threshold": None
        if not thr_values
        else {"min": min(thr_values), "max": max(thr_values), "n_runs": len(thr_values)},
        "eval_runs": len(confirmed),
        "detected_runs": len(detected),
        "detection_rate": round(len(detected) / len(confirmed), 4) if confirmed else None,
        "delay_min": _summary([r["delay_min"] for r in detected]),
        "start_error_min": _summary([r["start_error_min"] for r in detected]),
        "false_positives": fp,
        "normal_windows": normal_windows,
        "normal_windows_judged": judged_normal,
        "normal_windows_deferred": deferred_normal,
        "normal_hours": round(normal_hours, 3),
        "normal_hours_judged": round(judged_hours, 3),
        "fp_per_hour": round(fp / judged_hours, 4) if judged_hours else None,
        "not_evaluable_runs": not_evaluable,
        "baseline_not_ready_runs": [r["run_id"] for r in per_run if not r["baseline_ready"]],
        "by_scenario": by_scenario,
        "per_run": per_run,
    }


# ---------- 실행 ----------


def load_dump(
    dump: Path, embedding_model: str | None
) -> tuple[list[dict], list[dict], list[Sample], str | None]:
    runs = read_jsonl(dump / "runs.jsonl")
    events = read_jsonl(dump / "events.jsonl")
    index = read_jsonl(dump / "embeddings.jsonl")
    embeddings: dict[int, Sequence[float]] = {}
    model = embedding_model
    if index:
        if model is None:
            model = Counter(row["model_name"] for row in index).most_common(1)[0][0]
        matrix = np.load(dump / "embeddings.npy", mmap_mode="r")
        embeddings = {
            int(row["trace_pk"]): matrix[row["row"]] for row in index if row["model_name"] == model
        }
    samples = build_samples(
        read_jsonl(dump / "traces.jsonl"), read_jsonl(dump / "evaluations.jsonl"), embeddings
    )
    return runs, events, samples, model


def result_dir_name(experiment: str, seeds: Sequence[int], today: date) -> str:
    return f"{today:%Y%m%d}-drift-offline-{experiment}-s{min(seeds)}-{max(seeds)}"


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _pkg(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "not installed"


def env_text(command: str) -> str:
    return "\n".join(
        [
            f"git_commit: {_git_commit()}",
            f"host: {platform.platform()}, {platform.processor()}, Python {platform.python_version()}",
            "machine: 로컬 참고값 (Vultr 측정 아님, protocol.md > 0.4)",
            f"packages: numpy {_pkg('numpy')}, scipy {_pkg('scipy')}, pyyaml {_pkg('pyyaml')}",
            f"command: {command}",
            "",
        ]
    )


RESOURCE_LIMITATION = (
    "자원 기록: peak_traced_mib는 tracemalloc 기준이라 파이썬 메모리 할당만 잰다. mmap으로 읽은 "
    "embeddings.npy와 네이티브 라이브러리 내부 할당은 빠지므로 프로세스 최대 메모리(RSS)보다 "
    "작을 수 있다. elapsed_sec는 tracemalloc 추적이 켜진 상태의 시간이라 추적 부담이 들어 있다"
)


def resource_usage(started: float) -> dict[str, float]:
    """`started`(perf_counter) 이후 벽시계 시간과 tracemalloc 최대 추적 메모리."""
    _, peak = tracemalloc.get_traced_memory()
    return {
        "elapsed_sec": round(time.perf_counter() - started, 3),
        "peak_traced_mib": round(peak / 2**20, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--dump", type=Path, default=None, help="기본값: 설정의 dump_dir")
    args = parser.parse_args()
    cfg = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    dump = args.dump or Path(cfg["dump_dir"])

    tracemalloc.start()
    started = time.perf_counter()
    run_rows, event_rows, samples, model = load_dump(dump, cfg.get("embedding_model"))
    runs, excluded = prepare_runs(run_rows, event_rows, cfg["control_scenario"])
    if not runs:
        raise SystemExit(f"{dump}: 지표를 계산할 회차가 없음 (제외 {len(excluded)}건)")
    metrics, predictions = evaluate(runs, samples, cfg)
    metrics["resources"] = resource_usage(started)
    tracemalloc.stop()
    metrics["limitations"].append(RESOURCE_LIMITATION)
    metrics["data"]["excluded_runs"] = excluded
    metrics["data"]["embedding_model"] = model
    manifest = dump / "manifest.json"
    metrics["data"]["dump"] = (
        json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else None
    )

    name = result_dir_name(cfg["experiment"], metrics["seeds"], date.today())
    out = Path(cfg["results_root"]) / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "config.yaml").write_text(
        yaml.safe_dump({**cfg, "dump_dir": str(dump)}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    (out / "env.txt").write_text(env_text(" ".join(["python", *sys.argv])), encoding="utf-8")
    pred_dir = Path(cfg["predictions_root"]) / name
    pred_dir.mkdir(parents=True, exist_ok=True)
    with (pred_dir / "predictions.jsonl").open("w", encoding="utf-8") as f:
        for row in predictions:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"결과: {out}")
    print(f"창별 예측: {pred_dir / 'predictions.jsonl'}")


if __name__ == "__main__":
    main()
