"""과제 C 오프라인 재판정 — 합성 픽스처(0.5 rps · 90분 · 30분 시점 주입)로 DB 없이 검증."""

import math
import random
import time
import tracemalloc
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from src.drift.types import DriftVerdict, WindowStats
from src.evaluate import drift_offline as off
from src.evaluate.drift_offline import Run, Sample, Win

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "drift" / "c_offline.yaml"
T0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
DIM = 8


@pytest.fixture(scope="module")
def cfg() -> dict[str, Any]:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def vec(direction: int, rng: random.Random) -> list[float]:
    v = [rng.gauss(0, 0.05) for _ in range(DIM)]
    v[direction] += 1.0
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


def synth_run(
    run_id: str,
    scenario: str,
    seed: int,
    start: datetime,
    *,
    degrade: bool = True,
    control: bool = False,
    warmup_min: int = 60,
    duration_min: int = 90,
    inject_min: int = 30,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[Sample]]:
    """회차 1개: 준비 트래픽 + 회차 트래픽(2초 간격 = 0.5 rps). 주입 후 품질·임베딩이 바뀐다."""
    rng = random.Random(seed)
    inject = start + timedelta(minutes=inject_min)
    samples = []
    t = start - timedelta(minutes=warmup_min)
    pk = seed * 100_000
    while t < start + timedelta(minutes=duration_min):
        bad = degrade and not control and t >= inject
        samples.append(
            Sample(
                trace_pk=pk,
                started_at=t,
                run_id=run_id if t >= start else None,
                quality=rng.uniform(0.35, 0.6) if bad else rng.uniform(0.75, 0.95),
                hallucinated=rng.random() < (0.4 if bad else 0.05),
                has_stage2=False,
                embedding=vec(1 if bad else 0, rng),
            )
        )
        pk += 1
        t += timedelta(seconds=2)
    run = {
        "id": run_id,
        "scenario_id": scenario,
        "seed": seed,
        "mode": "experiment",
        "status": "COMPLETED",
        "started_at": start.isoformat(),
        "ended_at": (start + timedelta(minutes=duration_min)).isoformat(),
    }
    events = []
    if not control:
        events = [
            {
                "run_id": run_id,
                "applied_at": (start + timedelta(minutes=20)).isoformat(),
                "is_decoy": True,
            },
            {"run_id": run_id, "applied_at": inject.isoformat(), "is_decoy": False},
        ]
    return run, events, samples


def build(specs: Sequence[tuple[str, int, dict[str, Any]]]) -> tuple[list[Run], list[Sample]]:
    rows, evs, samples = [], [], []
    for i, (scenario, seed, kw) in enumerate(specs):
        r, e, s = synth_run(f"run-{i}", scenario, seed, T0 + timedelta(hours=4 * i), **kw)
        rows.append(r)
        evs += e
        samples += s
    runs, excluded = off.prepare_runs(rows, evs, "SCN-000")
    assert not excluded
    return runs, sorted(samples, key=lambda s: s.started_at)


def result(metrics: dict[str, Any], method: str, window: str, level: float) -> dict[str, Any]:
    for r in metrics["results"]:
        if r["method"] == method and r["window"] == window and level in r["sensitivity"].values():
            return r
    raise AssertionError(f"no result for {method} {window} {level}")


# ---------- 입력 ----------


def test_build_samples_uses_latest_eval_and_stage2_first() -> None:
    at = "2026-12-01T00:00:00+00:00"
    traces = [
        {"id": 1, "started_at": at, "injection_run_id": "r"},
        {"id": 2, "started_at": at, "injection_run_id": None},
        {"id": 3, "started_at": at, "injection_run_id": "r"},  # 1단계 없음 → 세지 않음
    ]
    evals = [
        {"id": 1, "trace_pk": 1, "stage": 1, "score": 0.9, "label": "HALLUCINATED",
         "created_at": "2026-12-01T00:00:01+00:00"},
        {"id": 2, "trace_pk": 1, "stage": 1, "score": 0.2, "label": "SUPPORTED",
         "created_at": "2026-12-01T00:00:02+00:00"},  # 최신 1단계
        {"id": 3, "trace_pk": 2, "stage": 1, "score": 0.1, "label": "SUPPORTED",
         "created_at": "2026-12-01T00:00:01+00:00"},
        {"id": 4, "trace_pk": 2, "stage": 2, "score": 0.3, "label": "HALLUCINATED",
         "created_at": "2026-12-01T00:00:03+00:00"},
        {"id": 5, "trace_pk": 3, "stage": 2, "score": 0.9, "label": "SUPPORTED",
         "created_at": "2026-12-01T00:00:03+00:00"},
    ]  # fmt: skip
    s1, s2 = off.build_samples(traces, evals)
    assert (s1.trace_pk, s1.quality, s1.hallucinated, s1.has_stage2) == (1, 0.8, False, False)
    assert (s2.trace_pk, s2.quality, s2.hallucinated, s2.has_stage2) == (2, 0.3, True, True)
    assert s2.run_id is None


def test_build_samples_falls_back_to_stage1_label_when_stage2_label_missing() -> None:
    traces = [{"id": 1, "started_at": "2026-12-01T00:00:00+00:00", "injection_run_id": None}]
    evals = [
        {"id": 1, "trace_pk": 1, "stage": 1, "score": 0.9, "label": "HALLUCINATED",
         "created_at": "2026-12-01T00:00:01+00:00"},
        {"id": 2, "trace_pk": 1, "stage": 2, "score": 0.4, "label": None,
         "created_at": "2026-12-01T00:00:02+00:00"},
    ]  # fmt: skip
    (s,) = off.build_samples(traces, evals)
    assert s.quality == 0.4 and s.hallucinated  # coalesce(s2.label, s1.label)


def test_prepare_runs_excludes_aborted_and_marks_control() -> None:
    base = {"mode": "experiment", "status": "COMPLETED", "started_at": T0.isoformat(),
            "ended_at": (T0 + timedelta(minutes=90)).isoformat()}  # fmt: skip
    runs = [
        {**base, "id": "c", "scenario_id": "SCN-000", "seed": 1000},
        {**base, "id": "a", "scenario_id": "SCN-001", "seed": 42},
        {**base, "id": "b", "scenario_id": "SCN-001", "seed": 43},
        {**base, "id": "d", "scenario_id": "SCN-001", "seed": 44, "status": "ABORTED"},
    ]
    events = [
        {"run_id": "a", "applied_at": (T0 + timedelta(minutes=30)).isoformat(), "is_decoy": False},
        {"run_id": "b", "applied_at": None, "is_decoy": False},
    ]
    kept, excluded = off.prepare_runs(runs, events, "SCN-000")
    assert [(r.id, r.is_control) for r in kept] == [("c", True), ("a", False)]
    assert kept[1].injected_at == T0 + timedelta(minutes=30)
    assert {e["run_id"] for e in excluded} == {"b", "d"}


# ---------- 창 ----------


def _s(t: datetime) -> Sample:
    return Sample(0, t, None, 0.9, False, False)


def test_time_window_boundary_goes_to_next_window() -> None:
    at_end = T0 + timedelta(minutes=5)
    wins = off.time_windows([_s(T0), _s(at_end - timedelta(seconds=1)), _s(at_end)], 300, T0,
                            T0 + timedelta(minutes=10))  # fmt: skip
    assert [len(w.samples) for w in wins] == [2, 1]
    assert wins[0].end == at_end == wins[1].start


def test_time_windows_are_epoch_aligned() -> None:
    wins = off.time_windows([], 900, T0 + timedelta(minutes=7), T0 + timedelta(minutes=31))
    assert [w.start for w in wins] == [T0, T0 + timedelta(minutes=15), T0 + timedelta(minutes=30)]


def test_count_windows_chunks_by_150() -> None:
    samples = [_s(T0 + timedelta(seconds=2 * i)) for i in range(320)]
    wins = off.count_windows(samples, 150)
    assert [len(w.samples) for w in wins] == [150, 150, 20]
    assert wins[0].start == T0 and wins[0].end == T0 + timedelta(seconds=2 * 149)


class ScriptedDetector:
    """창 시작 시각으로 저하 여부를 정하고, 받은 baseline을 기록한다."""

    name = "fixed_threshold"
    required_metric = "quality_score"

    def __init__(self, drift_at: set[int]) -> None:
        self.drift_at = drift_at
        self.seen: list[list[str]] = []

    def judge(
        self, current: WindowStats, baseline: Sequence[WindowStats], config: Any = None
    ) -> DriftVerdict:
        self.seen.append([w["window_start"] for w in baseline])
        i = len(self.seen) - 1
        return {"is_drift": i in self.drift_at, "drift_score": 0.0, "deferred": False, "detail": ""}


def test_judge_series_excludes_incident_windows_from_baseline() -> None:
    wins = [Win(T0 + timedelta(minutes=5 * i), T0 + timedelta(minutes=5 * i + 5),
                [_s(T0)] * 30) for i in range(8)]  # fmt: skip
    det = ScriptedDetector(drift_at={2})
    off.judge_series(wins, det, {}, baseline_n=12)
    # 창 2 저하 → 2·3·4(정상 2개 연속으로 종료)는 baseline에서 빠지고 5부터 다시 들어간다
    idx = {w.start.isoformat(): i for i, w in enumerate(wins)}
    assert [idx[s] for s in det.seen[7]] == [0, 1, 5, 6]


def test_judge_series_skips_small_windows_in_baseline() -> None:
    wins = [Win(T0, T0, [_s(T0)] * 29), Win(T0, T0, [_s(T0)] * 30), Win(T0, T0, [_s(T0)] * 30)]
    det = ScriptedDetector(drift_at=set())
    off.judge_series(wins, det, {}, baseline_n=12)
    assert [len(b) for b in det.seen] == [0, 0, 1]


# ---------- 보정 ----------


def test_quantile_threshold_extrapolates_and_clamps() -> None:
    values = [i / 100 for i in range(100)]
    ok = off.quantile_threshold(values, 0.95, 0.0, 1.0)
    assert not ok["extrapolated"] and ok["value"] == pytest.approx(0.9405)
    few = off.quantile_threshold(values[:10], 0.99, 0.0, 1.0)
    assert few["extrapolated"] and few["value"] == 0.09
    neg = off.quantile_threshold([-0.3, -0.2], 0.95, 0.0, 1.0)
    assert neg["clamped"] and neg["value"] == 0.0
    assert off.quantile_threshold([], 0.95, 0.0, 1.0)["value"] is None


def _runs(n_control: int, per_scenario: int, cfg: dict[str, Any]) -> list[Run]:
    out = [Run(f"c{i}", "SCN-000", 1000 + i, T0, T0, None) for i in range(n_control)]
    for s in cfg["scenarios"]:
        out += [Run(f"{s}-{i}", s, 42 + i, T0, T0, T0) for i in range(per_scenario)]
    return out


@pytest.mark.parametrize(
    ("n_control", "per_scenario", "mode", "n_calib", "n_eval", "flags", "compliant"),
    [
        (10, 10, "split_runs", 5, 5, [], True),
        (12, 10, "split_runs", 5, 7, [], True),
        (10, 2, "split_runs", 5, 5, ["underpowered"], False),
        (3, 10, "split_runs", 2, 1, ["underpowered"], False),
        (2, 1, "split_runs", 1, 1, ["underpowered"], False),
        (1, 1, "split_time", 0, 1, ["underpowered", "single_control_time_split"], False),
        (0, 1, "leave_one_run_out", 0, 0, ["underpowered", "no_control"], False),
    ],
)
def test_plan_calibration_by_control_count(
    cfg: dict[str, Any], n_control: int, per_scenario: int, mode: str, n_calib: int,
    n_eval: int, flags: list[str], compliant: bool,
) -> None:  # fmt: skip
    plan = off.plan_calibration(_runs(n_control, per_scenario, cfg), cfg)
    assert plan.mode == mode and plan.flags == flags and plan.protocol_compliant is compliant
    assert len(plan.calibration_run_ids) == n_calib and len(plan.eval_controls) == n_eval
    # 보정 회차는 시드 순 앞쪽
    assert plan.calibration_run_ids == {f"c{i}" for i in range(n_calib)}


def test_plan_single_scenario_without_control_is_in_sample(cfg: dict[str, Any]) -> None:
    plan = off.plan_calibration([Run("a", "SCN-001", 42, T0, T0, T0)], cfg)
    assert plan.flags == ["underpowered", "no_control", "in_sample"]


# ---------- 저하 확인 ----------


def test_two_proportion_one_sided() -> None:
    assert off.two_proportion_greater(5, 100, 20, 100) < 0.01
    assert off.two_proportion_greater(20, 100, 5, 100) > 0.99
    assert off.two_proportion_greater(0, 10, 0, 10) == 1.0


def test_degradation_requires_effect_size_and_marks_label_source(cfg: dict[str, Any]) -> None:
    runs, samples = build([("SCN-001", 42, {}), ("SCN-002", 43, {"degrade": False})])
    by_run = {r.id: off.run_samples(r, samples, timedelta(minutes=60)) for r in runs}
    d = off.degradation(runs, by_run, cfg)
    assert d["SCN-001"]["confirmed"] and d["SCN-001"]["pre_n"] == 900
    assert d["SCN-001"]["post_n"] == 1800
    assert not d["SCN-002"]["confirmed"]
    assert d["SCN-001"]["label_source"] == "final_label"


# ---------- 전체 ----------


@pytest.fixture(scope="module")
def two_controls(cfg: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    runs, samples = build(
        [
            ("SCN-000", 1000, {"control": True}),
            ("SCN-000", 1001, {"control": True}),
            ("SCN-001", 42, {}),
            ("SCN-002", 43, {"degrade": False}),
        ]
    )
    return off.evaluate(runs, samples, cfg)


def test_detects_injected_drift_with_window_end_delay(
    two_controls: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    metrics, _ = two_controls
    assert metrics["status"]["calibration_mode"] == "split_runs"
    assert metrics["status"]["flags"] == ["underpowered"]
    assert metrics["data"]["calibration_control_seeds"] == [1000]
    for method, level in [
        ("fixed_threshold:quality_score", 0.99),
        ("ks_test:quality_score", 0.001),
        ("embedding_distance:embedding_distance", 0.99),
    ]:
        r = result(metrics, method, "time_5m", level)
        assert r["detection_rate"] == 1.0, method
        # 주입이 창 경계(30분)에 있으므로 첫 주입 후 창 [30, 35)분의 끝 − 주입 시각 = 5분
        assert r["delay_min"]["median"] == 5.0, method
        assert r["start_error_min"]["median"] == 0.0, method
    r15 = result(metrics, "ks_test:quality_score", "time_15m", 0.01)
    assert r15["detection_rate"] == 1.0 and r15["delay_min"]["median"] == 15.0
    rc = result(metrics, "ks_test:quality_score", "count_150", 0.01)
    assert rc["detection_rate"] == 1.0 and 4.9 < rc["delay_min"]["median"] < 5.0


def test_not_degraded_scenario_is_excluded_from_denominator(
    two_controls: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    metrics, _ = two_controls
    r = result(metrics, "fixed_threshold:quality_score", "time_5m", 0.95)
    assert r["eval_runs"] == 1  # SCN-002는 저하 미확인 → 분모에서 제외
    assert r["by_scenario"]["SCN-002"]["degradation_confirmed"] is False
    assert metrics["degradation"]["SCN-002"]["status"] == "not_confirmed"


def test_false_positives_counted_on_normal_windows_only(
    two_controls: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    metrics, predictions = two_controls
    r = result(metrics, "fixed_threshold:quality_score", "time_5m", 0.95)
    # 평가 대조 1회(150분 = 30창) + 시나리오 2회의 주입 전(준비 60분 + 30분 = 18창씩)
    assert r["normal_windows"] == 30 + 18 + 18
    assert r["normal_hours"] == pytest.approx(66 * 5 / 60)
    # baseline 12개가 찰 때까지 보류된 창은 분모에서 빠지고 보류 수로 따로 보고된다
    assert r["normal_windows_deferred"] > 0
    assert r["normal_windows_judged"] + r["normal_windows_deferred"] == r["normal_windows"]
    assert r["normal_hours_judged"] == pytest.approx(r["normal_windows_judged"] * 5 / 60)
    assert r["normal_hours_judged"] < r["normal_hours"]
    assert r["fp_per_hour"] == pytest.approx(
        r["false_positives"] / r["normal_hours_judged"], abs=1e-4
    )
    segments = {p["segment"] for p in predictions if p["window"] == "time_5m"}
    assert segments == {"pre", "post", "control_eval"}


def test_per_run_marks_baseline_ready_with_warmup(
    two_controls: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    metrics, _ = two_controls
    for window, n in [("time_5m", 12), ("time_15m", 4)]:
        r = result(metrics, "ks_test:quality_score", window, 0.01)
        # 준비 60분 + 주입 전 30분이면 주입 전 정상 창만으로 baseline이 찬다
        assert all(p["baseline_ready"] for p in r["per_run"]), window
        assert {p["baseline_pre_injection_windows"] for p in r["per_run"]} == {n}
        assert r["baseline_not_ready_runs"] == []


def test_per_run_marks_baseline_not_ready_without_warmup(cfg: dict[str, Any]) -> None:
    runs, samples = build([("SCN-001", 42, {"warmup_min": 0}), ("SCN-001", 43, {})])
    metrics, _ = off.evaluate(runs, samples, cfg)
    r = result(metrics, "ks_test:quality_score", "time_5m", 0.01)
    by_run = {p["run_id"]: p for p in r["per_run"]}
    # 준비 트래픽이 없으면 주입 전 창 6개뿐 → 주입 후 창이 baseline에 섞인다
    assert by_run["run-0"]["baseline_ready"] is False
    assert by_run["run-0"]["baseline_pre_injection_windows"] == 6
    assert by_run["run-1"]["baseline_ready"] is True
    assert r["baseline_not_ready_runs"] == ["run-0"]


def test_baseline_readiness_without_post_injection_window() -> None:
    wins = [Win(T0, T0 + timedelta(minutes=5), [_s(T0)] * 30)]
    judged = off.judge_series(wins, ScriptedDetector(drift_at=set()), {}, baseline_n=12)
    ready = off.baseline_readiness(wins, judged, T0 + timedelta(hours=1), 12)
    assert ready == {"baseline_ready": False, "baseline_pre_injection_windows": 0}


def test_resource_usage_reports_time_and_peak_memory() -> None:
    tracemalloc.start()
    try:
        started = time.perf_counter()
        block = [0.0] * 200_000  # 약 1.5MiB
        usage = off.resource_usage(started)
        del block
    finally:
        tracemalloc.stop()
    assert usage["elapsed_sec"] >= 0
    assert usage["peak_traced_mib"] >= 1.0


def test_metrics_carry_definitions_and_limitations(
    two_controls: tuple[dict[str, Any], list[dict[str, Any]]],
) -> None:
    metrics, _ = two_controls
    assert "창의 끝" in metrics["definitions"]["detection_delay_min"]
    assert any("최종 라벨" in x for x in metrics["limitations"])
    assert metrics["judge_ms"]["ks_test:quality_score|time_5m"]["n"] > 0
    assert set(metrics["calibration"]["thresholds"]) == {
        "fixed_threshold:quality_score",
        "embedding_distance:embedding_distance",
        "fixed_threshold:hallucination_rate",
    }


@pytest.mark.parametrize("n_control", [0, 1])
def test_runs_with_few_or_no_controls(cfg: dict[str, Any], n_control: int) -> None:
    specs: list[tuple[str, int, dict[str, Any]]] = [
        ("SCN-000", 1000 + i, {"control": True}) for i in range(n_control)
    ]
    runs, samples = build([*specs, ("SCN-001", 42, {}), ("SCN-001", 43, {})])
    metrics, _ = off.evaluate(runs, samples, cfg)
    expected = "leave_one_run_out" if n_control == 0 else "split_time"
    assert metrics["status"]["calibration_mode"] == expected
    r = result(metrics, "fixed_threshold:quality_score", "time_5m", 0.95)
    assert r["eval_runs"] == 2 and r["detection_rate"] == 1.0


def test_no_runs_is_error(cfg: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        off.evaluate([], [], cfg)


def test_result_dir_name() -> None:
    name = off.result_dir_name("c-offline-v1", [1000, 42, 51], date(2026, 12, 7))
    assert name == "20261207-drift-offline-c-offline-v1-s42-1000"
