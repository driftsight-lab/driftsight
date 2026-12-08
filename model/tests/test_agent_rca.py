"""과제 D 원인 지목 오프라인 평가 — 합성 덤프로 연결·분류·기준선·비용·근거 정확성 확인."""

import csv
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from src.evaluate import agent_rca as rca
from src.evaluate.drift_export import QUERIES
from src.evaluate.drift_offline import prepare_runs

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
CFG: dict[str, Any] = {
    "experiment": "test",
    "control_scenario": "SCN-000",
    "top_k": 3,
    "baseline": {"lookback_hours": 24, "non_cause_kinds": ["notification"]},
    "warmup_minutes": 60,
    "degradation": {"pre_minutes": 30, "post_minutes": 60, "alpha": 0.05, "min_increase": 0.02},
}


def iso(minutes: float, base: datetime = T0) -> str:
    return (base + timedelta(minutes=minutes)).isoformat()


def build_dump() -> dict[str, list[dict[str, Any]]]:
    """회차 4개(각 2시간 간격) + 대조 1개.

    - r1 SCN-001 s42: 디코이(+20) → 정답(+30). 에이전트가 정답 지목.
    - r2 SCN-001 s43: 디코이 → 정답. 에이전트가 디코이 지목, 2위가 정답.
    - r3 SCN-001 s44: 디코이 → 정답. 인시던트 없음(미탐지).
    - r4 SCN-002 s45: 디코이 없음. 폴백.
    """
    runs, events, changes, incidents, steps, windows = [], [], [], [], [], []
    cid = 100
    specs = [
        ("r1", "SCN-001", 42, True, "agent_correct"),
        ("r2", "SCN-001", 43, True, "agent_decoy"),
        ("r3", "SCN-001", 44, True, None),
        ("r4", "SCN-002", 45, False, "fallback"),
    ]
    for n, (rid, scn, seed, with_decoy, kind) in enumerate(specs):
        base = T0 + timedelta(hours=2 * n)
        runs.append(
            {
                "id": rid,
                "scenario_id": scn,
                "seed": seed,
                "mode": "experiment",
                "status": "COMPLETED",
                "started_at": iso(0, base),
                "ended_at": iso(90, base),
            }
        )
        # 회차 시작 baseline 적용 변경(주입 이벤트 없음 → 기타)
        changes.append(
            {"id": cid, "kind": "prompt", "changed_at": iso(0, base), "source": "injection"}
        )
        other = cid
        cid += 1
        decoy = None
        if with_decoy:
            decoy = cid
            changes.append({"id": cid, "kind": "model", "changed_at": iso(20, base)})
            events.append(
                {
                    "run_id": rid,
                    "applied_at": iso(20, base),
                    "is_decoy": True,
                    "version_change_id": cid,
                }
            )
            cid += 1
        correct = cid
        changes.append({"id": cid, "kind": "prompt", "changed_at": iso(30, base)})
        events.append(
            {
                "run_id": rid,
                "applied_at": iso(30, base),
                "is_decoy": False,
                "version_change_id": cid,
            }
        )
        cid += 1
        # 정답 뒤 알림 설정 변경 — 원인 후보에서 제외되어야 한다
        changes.append({"id": cid, "kind": "notification", "changed_at": iso(33, base)})
        cid += 1
        # 주입 전 인시던트(연결되면 안 된다)
        incidents.append(_incident(f"{rid}-early", iso(15, base), None, False, None, wid=None))
        if kind is None:
            continue
        wid = len(windows) + 1
        windows.append({"id": wid, "window_start": iso(30, base)})
        if kind == "agent_correct":
            cands = [correct, decoy]
        elif kind == "agent_decoy":
            cands = [decoy, correct, other]
        else:
            cands = [correct]
        incidents.append(
            _incident(rid, iso(40, base), cands, kind == "fallback", cands[0], wid=wid)
        )
        incidents.append(_incident(f"{rid}-late", iso(60, base), [other], False, other, wid=None))
        if kind != "fallback":
            for step in (1, 2):
                steps.append(
                    {
                        "incident_id": rid,
                        "step_no": step,
                        "tool_name": "list_version_changes",
                        "tool_args": {},
                        "tool_result": {"n": step},
                        "input_tokens": 1000,
                        "output_tokens": 100,
                        "created_at": iso(40 + step, base),
                    }
                )
    runs.append(
        {
            "id": "c1",
            "scenario_id": "SCN-000",
            "seed": 1000,
            "mode": "experiment",
            "status": "COMPLETED",
            "started_at": iso(0, T0 + timedelta(hours=10)),
            "ended_at": iso(90, T0 + timedelta(hours=10)),
        }
    )
    return {
        "runs": runs,
        "events": events,
        "version_changes": changes,
        "incidents": incidents,
        "agent_steps": steps,
        "quality_windows": windows,
    }


def _incident(
    iid: str,
    detected: str,
    cands: list[int] | None,
    fallback: bool,
    top1: int | None,
    wid: int | None,
) -> dict[str, Any]:
    result = None
    if cands is not None:
        result = {
            "candidates": [{"rank": i, "change_id": c} for i, c in enumerate(cands, start=1)],
            "summary": "s",
            "estimated_start_at": None,
            "fallback_reason": "max_calls" if fallback else None,
            # 도구 호출 2회(1000/100씩) + 최종 결론 호출(500/50). 폴백 r4는 steps가 없다
            "usage": {"calls": 3, "input_tokens": 2500, "output_tokens": 250, "cost_usd": 0.01},
        }
    created = datetime.fromisoformat(detected)
    return {
        "id": iid,
        "detected_at": detected,
        "estimated_start_at": detected,
        "trigger_window_id": wid,
        "status": "RESOLVED",
        "agent_fallback": fallback,
        "agent_result": result,
        "top1_version_change_id": top1,
        "created_at": detected,
        "updated_at": (created + timedelta(seconds=90)).isoformat(),
    }


def prepared(dump: dict[str, list[dict[str, Any]]]) -> tuple[Any, ...]:
    runs, _ = prepare_runs(dump["runs"], dump["events"], "SCN-000")
    labels = rca.label_runs(runs, dump["events"])
    incidents = rca.load_incidents(dump["incidents"], dump["agent_steps"], dump["quality_windows"])
    changes = rca.load_changes(dump["version_changes"])
    return labels, incidents, changes


def test_dump_includes_task_d_tables() -> None:
    assert {"incidents", "agent_steps"} <= set(QUERIES)
    assert "versions" not in QUERIES  # 평가에서 읽지 않는다


def test_match_first_incident_after_injection_inside_run() -> None:
    labels, incidents, _ = prepared(build_dump())
    by_run = {lab.run.id: lab for lab in labels}
    assert [lab.run.id for lab in labels] == ["r1", "r2", "r3", "r4"]  # 대조 회차는 평가하지 않는다
    assert rca.match_incident(by_run["r1"], incidents).id == "r1"  # 주입 전·이후 둘째는 건너뜀
    assert rca.match_incident(by_run["r3"], incidents) is None
    assert by_run["r1"].condition == rca.WITH_DECOY and by_run["r4"].condition == rca.NO_DECOY


def test_classify_outcomes() -> None:
    labels, _, _ = prepared(build_dump())
    lab = labels[0]
    (correct,), (decoy,) = lab.correct, lab.decoy
    assert rca.classify(correct, lab) == rca.CORRECT
    assert rca.classify(decoy, lab) == rca.DECOY
    assert rca.classify(999, lab) == rca.OTHER
    assert rca.classify(None, lab) == rca.NONE


def test_rule_based_excludes_notification_and_out_of_scope() -> None:
    changes = rca.load_changes(
        [
            {"id": 1, "kind": "prompt", "changed_at": iso(-25 * 60)},  # 범위 밖
            {"id": 2, "kind": "model", "changed_at": iso(10)},
            {"id": 3, "kind": "notification", "changed_at": iso(20)},
            {"id": 4, "kind": "prompt", "changed_at": iso(40)},  # 기준 시각 이후
        ]
    )
    pick = rca.rule_based_top1
    kw = {"non_cause_kinds": ["notification"]}
    assert (
        pick(changes, scope_start=T0 - timedelta(hours=24), before=T0 + timedelta(minutes=30), **kw)
        == 2
    )
    assert pick(changes, scope_start=T0 - timedelta(hours=24), before=T0, **kw) is None
    # 같은 시각이면 기준 시각 포함(backend rule_based와 같다)
    assert pick(changes, scope_start=T0, before=T0 + timedelta(minutes=10), **kw) == 2


def test_baseline_uses_trigger_window_then_incident_estimate() -> None:
    labels, incidents, changes = prepared(build_dump())
    inc = next(i for i in incidents if i.id == "r1")
    base = rca.baseline_top1(inc, changes, CFG)
    (correct,) = labels[0].correct
    assert base["detected_at"] == correct  # 감지 직전 변경 = 정답 (디코이가 앞에 있어서)
    assert base["start_reference_source"] == "trigger_window"
    assert base["estimated_start_at"] == correct  # 트리거 창 시작(+30)과 같은 시각 포함
    inc.trigger_start = None
    assert rca.baseline_top1(inc, changes, CFG)["start_reference_source"] == (
        "incident_estimated_start_at"
    )


def test_investigation_cost_sources() -> None:
    _, incidents, _ = prepared(build_dump())
    by_id = {i.id: i for i in incidents}
    agent = rca.investigation_cost(by_id["r1"])
    assert agent["tool_calls"] == 2 and agent["cost_usd"] == 0.01
    # 토큰은 최종 결론 호출까지 든 usage 기준, agent_steps 합은 따로
    assert agent["tokens"] == 2750 and agent["token_source"] == "agent_result.usage"
    assert (agent["step_input_tokens"], agent["step_output_tokens"]) == (2000, 200)
    assert agent["step_tokens"] == 2200
    assert agent["duration_sec"] == 60 and agent["duration_source"] == "agent_steps"
    fb = rca.investigation_cost(by_id["r4"])  # agent_steps 없음 → usage·created/updated
    assert fb["tool_calls"] == 3 and fb["token_source"] == "agent_result.usage"
    assert fb["tokens"] == 2750 and fb["step_tokens"] == 0
    assert fb["duration_sec"] == 90 and fb["duration_source"] == "incident_created_updated"


def test_investigation_cost_falls_back_to_steps_without_usage_tokens() -> None:
    _, incidents, _ = prepared(build_dump())
    inc = next(i for i in incidents if i.id == "r1")
    assert inc.agent_result is not None
    inc.agent_result["usage"] = {"cost_usd": 0.01}  # 토큰 기록이 없는 결과
    cost = rca.investigation_cost(inc)
    assert cost["tokens"] == cost["step_tokens"] == 2200
    assert cost["token_source"] == "agent_steps"


def test_evaluate_overall_metrics() -> None:
    labels, incidents, changes = prepared(build_dump())
    degr = {"SCN-001": {"confirmed": True, "status": "confirmed"}}
    metrics, rows = rca.evaluate(labels, incidents, changes, degr, CFG)
    o = metrics["overall"]
    assert (o["runs"], o["detected_runs"], o["undetected_runs"]) == (4, 3, 1)
    assert (o["agent_runs"], o["fallback_runs"], o["pending_runs"]) == (2, 1, 0)
    a = o["agent"]
    assert a["top1_accuracy"] == 0.5 and a["top3_accuracy"] == 1.0
    assert a["top1_outcomes"] == {"correct": 1, "decoy": 1, "other": 0, "none": 0}
    assert a["decoy_rate"] == 0.5
    assert a["all_runs"] == {"n": 3, "top1_accuracy": 0.3333, "top3_accuracy": 0.6667}
    b = o["baseline"]["detected_at"]
    assert b["agent_set"]["top1_accuracy"] == 1.0 and b["matched"]["n"] == 3
    assert b["all_runs"]["top1_accuracy"] == 0.6667
    assert o["fallback"]["fallback_rate"] == 0.3333 and o["fallback"]["reasons"] == {"max_calls": 1}
    assert o["fallback"]["baseline_mismatch"] == 0
    assert o["cost"]["agent"]["tool_calls"]["sum"] == 4
    assert o["cost"]["agent"]["tokens"]["sum"] == 5500
    assert o["cost"]["agent"]["step_tokens"]["sum"] == 4400
    assert o["cost"]["all_investigated"]["incidents"] == 3

    s = metrics["by_scenario"]
    assert s["SCN-001"]["degradation_confirmed"] is True
    assert s["SCN-002"]["degradation_status"] == "not_computed"  # 제외하지 않고 표시만
    assert metrics["by_condition"]["no_decoy"]["runs"] == 1
    assert metrics["data"]["runs_by_condition"] == {"no_decoy": 1, "with_decoy": 3}
    r2 = next(r for r in rows if r["run_id"] == "r2")
    assert r2["top1_outcome"] == rca.DECOY and r2["top3_hit"] is True


def test_other_outcome_is_not_decoy() -> None:
    dump = build_dump()
    for inc in dump["incidents"]:
        if inc["id"] == "r1":  # 1순위를 baseline 적용 변경으로 바꾼다
            inc["top1_version_change_id"] = 100
            inc["agent_result"]["candidates"][0]["change_id"] = 100
    metrics, _ = rca.evaluate(*prepared(dump), {}, CFG)
    out = metrics["overall"]["agent"]["top1_outcomes"]
    assert out["other"] == 1 and out["decoy"] == 1
    assert metrics["overall"]["agent"]["other_rate"] == 0.5


def _by_id(dump: dict[str, list[dict[str, Any]]], iid: str) -> dict[str, Any]:
    return next(i for i in dump["incidents"] if i["id"] == iid)


def test_pending_investigation_is_excluded_from_agent_metrics() -> None:
    dump = build_dump()
    r2 = _by_id(dump, "r2")  # 조사 미완료: 결론 없음, 폴백 아님
    r2["agent_result"], r2["top1_version_change_id"] = None, None
    metrics, rows = rca.evaluate(*prepared(dump), {}, CFG)
    o = metrics["overall"]
    assert (o["agent_runs"], o["fallback_runs"], o["pending_runs"]) == (1, 1, 1)
    assert o["agent"]["n"] == 1 and o["agent"]["top1_accuracy"] == 1.0
    assert next(r for r in rows if r["run_id"] == "r2")["state"] == "pending"


def test_runs_without_correct_change_are_counted() -> None:
    dump = build_dump()
    for e in dump["events"]:  # r3의 정답 이벤트가 변경 이력에 연결되지 않은 경우
        if e["run_id"] == "r3" and not e["is_decoy"]:
            e["version_change_id"] = None
    metrics, rows = rca.evaluate(*prepared(dump), {}, CFG)
    assert metrics["overall"]["runs_without_correct_change"] == 1
    assert next(r for r in rows if r["run_id"] == "r3")["has_correct_change"] is False


def test_mismatch_counters_flag_inconsistent_results() -> None:
    dump = build_dump()
    r1 = _by_id(dump, "r1")
    r1["top1_version_change_id"] = r1["agent_result"]["candidates"][1]["change_id"]  # 1순위와 다름
    r4 = _by_id(dump, "r4")  # 폴백 저장값이 재계산 기준선(감지 직전 변경)과 다름
    other = r4["agent_result"]["candidates"][0]["change_id"] - 1
    r4["top1_version_change_id"] = other
    r4["agent_result"]["candidates"][0]["change_id"] = other
    metrics, _ = rca.evaluate(*prepared(dump), {}, CFG)
    assert metrics["overall"]["agent"]["top1_candidate_mismatch"] == 1
    assert metrics["overall"]["fallback"]["baseline_mismatch"] == 1


def test_aux_baseline_picks_decoy_when_trigger_window_starts_before_injection() -> None:
    dump = build_dump()
    dump["quality_windows"][0]["window_start"] = iso(25)  # r1 트리거 창: 디코이(+20)·정답(+30) 사이
    labels, incidents, changes = prepared(dump)
    inc = next(i for i in incidents if i.id == "r1")
    base = rca.baseline_top1(inc, changes, CFG)
    (correct,) = labels[0].correct
    (decoy,) = labels[0].decoy
    assert base["detected_at"] == correct  # 기본 기준선은 감지 직전 변경
    assert base["estimated_start_at"] == decoy  # 보조 기준선은 저하 시작 직전 = 디코이


def write_ratings(path: Path, rows: list[tuple[str, str, str]]) -> Path:
    """rows: (incident_id, rater, 'YYNNY' 형식의 c1~c5)."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rca.RATING_COLUMNS)
        w.writeheader()
        for iid, rater, marks in rows:
            vals = {f"c{i + 1}": rca.YES if m == "Y" else rca.NO for i, m in enumerate(marks)}
            w.writerow({"incident_id": iid, "scenario_id": "SCN-001", "rater": rater, **vals})
    return path


def test_evidence_metrics_kappa_and_consensus(tmp_path: Path) -> None:
    rows = [
        ("i1", "A", "YYYNY"),
        ("i2", "A", "YYNYN"),
        ("i3", "A", "NYYYN"),
        ("i4", "A", "NYNNN"),
        ("i1", "B", "YYYNY"),
        ("i2", "B", "NYNNN"),
        ("i3", "B", "NYYYN"),
        ("i4", "B", "NYNNN"),
        ("i1", "consensus", "YYYNY"),
        ("i2", "consensus", "YYNYN"),
        ("i3", "consensus", "NYYYN"),
        ("zz", "A", "YYYYY"),
    ]
    ratings = rca.read_ratings([write_ratings(tmp_path / "r.csv", rows)])
    targets = {f"i{n}": "SCN-001" for n in range(1, 5)}
    ev = rca.evidence_metrics(ratings, targets)
    assert ev["raters"] == ["A", "B"] and ev["unknown_incident_ids"] == ["zz"]
    # c1: A=[Y,Y,N,N], B=[Y,N,N,N] → po=0.75, pe=0.5 → kappa=0.5
    assert ev["agreement"]["c1"] == {"n": 4, "disagreements": 1, "kappa": 0.5}
    assert ev["agreement"]["c2"]["disagreements"] == 0
    # 종합: A=[예,예,아니오,아니오], B=[예,아니오,아니오,아니오] (i2만 갈림)
    assert ev["agreement"]["composite"]["disagreements"] == 1
    assert ev["missing_consensus"] == ["i4"]
    overall = ev["overall"]  # consensus: i1 ok, i2 ok(c4), i3 c1 아니오
    assert (overall["n"], overall["evidence_accurate"], overall["c5_yes"]) == (3, 2, 1)
    assert ev["status"] == rca.CHECKLIST_STATUS


def test_evidence_needs_two_raters(tmp_path: Path) -> None:
    ratings = rca.read_ratings([write_ratings(tmp_path / "r.csv", [("i1", "A", "YYYYY")])])
    ev = rca.evidence_metrics(ratings, {"i1": "SCN-001"})
    assert ev["agreement"] is None and "2명" in ev["agreement_note"]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("incident_id,rater\n", "열 누락"),
        (",".join(rca.RATING_COLUMNS) + "\ni1,SCN-001,A,예,예,yes,예,예,\n", "c3"),
        (
            ",".join(rca.RATING_COLUMNS)
            + "\ni1,SCN-001,A,예,예,예,예,예,\ni1,SCN-001,A,예,예,예,예,예,\n",
            "이미 있음",
        ),
    ],
)
def test_read_ratings_rejects_bad_rows(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(rca.RatingError, match=message):
        rca.read_ratings([path])


def write_dump(root: Path, dump: dict[str, list[dict[str, Any]]]) -> Path:
    root.mkdir(parents=True)
    for name, rows in dump.items():
        with (root / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    return root


def test_main_writes_results_and_rating_sheet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dump = write_dump(tmp_path / "dump", build_dump())
    cfg = {
        **CFG,
        "dump_dir": str(dump),
        "results_root": str(tmp_path / "results"),
        "predictions_root": str(tmp_path / "pred"),
    }
    cfg_path = tmp_path / "d.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["agent_rca", "--config", str(cfg_path)])
    rca.main()

    (out,) = (tmp_path / "results").iterdir()
    assert out.name.endswith("-agent-rca-test-s42-45")
    assert {p.name for p in out.iterdir()} == {"metrics.json", "config.yaml", "env.txt"}
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["task"] == "D" and metrics["evidence"]["note"] == "평가자 CSV 미입력"

    pred = tmp_path / "pred" / out.name
    with (pred / "ratings_template.csv").open(encoding="utf-8-sig") as f:
        sheet = list(csv.DictReader(f))
    assert [r["incident_id"] for r in sheet] == ["r1", "r2"]  # 폴백 인시던트는 판정 대상 아님
    assert tuple(sheet[0]) == rca.RATING_COLUMNS
    packet = (pred / "rating_packet.md").read_text(encoding="utf-8")
    assert "## r1" in packet and "correct" not in packet  # 정답 여부는 넣지 않는다
    assert len((pred / "predictions.jsonl").read_text(encoding="utf-8").splitlines()) == 4
