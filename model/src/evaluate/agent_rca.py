"""과제 D 원인 변경 탐지 — 에이전트 원인 지목 오프라인 평가 (이슈 #147).

`drift_export`가 내린 덤프만 읽는 순수 계산이다(DB 접근 없음).

절차 (docs/experiments/protocol.md > 과제 D):
1. 회차: `mode='experiment'`·`status='COMPLETED'`이고 `applied_at`이 모두 채워진 시나리오 회차.
   정답 = `is_decoy=false` 이벤트의 `version_change_id`, 디코이 = `is_decoy=true` 이벤트의 것.
   디코이 이벤트가 있으면 `with_decoy`, 없으면 `no_decoy` 조건이다.
2. 인시던트 연결: 회차 구간 `[started_at, ended_at)` 안에서 정답 `applied_at` 이후 처음 감지된
   인시던트 1건. 없으면 미탐지 회차다.
3. 1순위 분류: 정답 / 디코이 / 기타(주입 이벤트에 연결되지 않은 변경 — baseline 적용·복원,
   앞 회차 변경 등) / 후보 없음.
4. 에이전트: Top-1 = `incidents.top1_version_change_id`, Top-3 = `agent_result.candidates`
   rank 1~3. `agent_fallback=true`와 조사 미완료(`agent_result` 없음)는 집계에서 뺀다.
   기본 분모는 연결된 인시던트, 보조 분모는 미탐지 회차를 오답으로 더한 전체 회차다.
5. 규칙 기반 기준선(덤프에서 재계산): 조사 범위 `[기준 시작 − 24시간, …)` 안의 변경 중
   `notification` 종류를 빼고 기준 시각 이전 가장 최근 1건.
   - 기본(`detected_at`): policies.md > 3.5, backend `rule_based`와 같다.
   - 보조(`estimated_start_at`): protocol.md "저하 시작 직전 변경". 기준 시각은 트리거 창의
     `window_start`(인시던트 생성 시 `estimated_start_at` 초깃값)를 쓰고, 창이 덤프에 없으면
     `incidents.estimated_start_at`으로 대신한다.
6. 조사 비용: 도구 호출 수는 `agent_steps`, 토큰·비용은 `agent_result.usage`(최종 결론 호출과
   결론 형식 오류로 다시 묻는 호출까지 포함). `agent_steps` 토큰 합은 `step_*`로 따로 보고한다.
   소요 시간은 `agent_steps` 첫 호출 → 마지막 호출, 없으면 `incidents.created_at → updated_at`.
7. 근거 정확성: 평가자 CSV(`incident_id, scenario_id, rater, c1~c5, memo`, 값은 예/아니오)를
   받아 두 평가자의 항목별·종합 Cohen's kappa와 불일치 건수, `rater=consensus` 행 기준 근거
   정확성(c1·c2 예 + c3·c4 중 하나 이상 예)과 c5 비율을 낸다. 체크리스트는 E-4 미확정 제안이다.
8. 저하 확인 여부: 과제 C와 같은 기준(`drift_offline.degradation`)으로 표시만 한다(제외하지 않음).

결과: `{results_root}/{YYYYMMDD}-agent-rca-{실험명}-s{첫시드}-{끝시드}/`에
`metrics.json`·`config.yaml`·`env.txt`. `{predictions_root}/{같은 이름}/`에 인시던트별 예측
`predictions.jsonl`, 평가자 CSV 양식 `ratings_template.csv`, 판정 자료 `rating_packet.md`.

재현 명령 (model/ 에서, drift_export 실행 후):
    uv run python -m src.evaluate.agent_rca --config configs/agent_rca/d_offline.yaml
    # 평가자 CSV를 채운 뒤 (평가자 2명 + consensus 행, 파일 여러 개 가능)
    uv run python -m src.evaluate.agent_rca --config configs/agent_rca/d_offline.yaml \
        --ratings ratings_a.csv ratings_b.csv ratings_consensus.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from src.evaluate.drift_offline import (
    Run,
    build_samples,
    degradation,
    env_text,
    parse_ts,
    prepare_runs,
    read_jsonl,
    run_samples,
)
from src.evaluate.judge_reliability import cohens_kappa

CORRECT, DECOY, OTHER, NONE = "correct", "decoy", "other", "none"
OUTCOMES = (CORRECT, DECOY, OTHER, NONE)
WITH_DECOY, NO_DECOY = "with_decoy", "no_decoy"
BASELINE_RULES = ("detected_at", "estimated_start_at")

CHECKLIST_ITEMS = ("c1", "c2", "c3", "c4", "c5")
CHECKLIST = {
    "c1": "사실성: 인용한 수치·시각·버전이 agent_steps 도구 호출 기록에 실제로 있다",
    "c2": "출처 일치: 근거마다 어떤 도구 호출 결과인지 연결되어 있다",
    "c3": "시점 연결: 변경 시각과 저하 시작 시각의 관계를 근거로 제시한다",
    "c4": "전후 비교: 변경 전·후 품질 차이(compare_versions 등)를 근거로 제시한다",
    "c5": "대안 배제: 다른 후보(특히 디코이)가 원인이 아닌 이유를 하나 이상 제시한다",
}
CHECKLIST_STATUS = "E-4 미확정 제안 체크리스트 (protocol.md > 과제 D 근거 정확성 체크리스트)"
RATING_COLUMNS = ("incident_id", "scenario_id", "rater", *CHECKLIST_ITEMS, "memo")
CONSENSUS = "consensus"
YES, NO = "예", "아니오"

DEFINITIONS = {
    "incident_match": "회차 [started_at, ended_at) 안에서 정답 applied_at 이후 처음 감지된 인시던트 "
    "1건. 없으면 미탐지 회차",
    "top1_accuracy": "에이전트 평가 대상(연결된 인시던트 중 agent_fallback=false이고 조사 완료) 중 "
    "incidents.top1_version_change_id가 정답 변경인 비율",
    "top3_accuracy": "같은 대상 중 agent_result.candidates rank 1~3 안에 정답 변경이 있는 비율",
    "all_runs": "보조: 미탐지 회차를 오답으로 더한 분모(폴백·조사 미완료 인시던트 회차는 제외)",
    "decoy_rate": "1순위가 디코이(is_decoy=true 이벤트의 변경)인 비율",
    "other_rate": "1순위가 주입 이벤트에 연결되지 않은 변경(baseline 적용·복원, 앞 회차 변경 등)인 "
    "비율. 디코이 오지목에 넣지 않는다",
    "baseline.detected_at": "규칙 기반(policies.md > 3.5): 조사 범위 안 detected_at 이전 가장 최근 "
    "변경(notification 종류 제외)",
    "baseline.estimated_start_at": "규칙 기반 보조(protocol.md > 과제 D): 저하 시작 추정 시각 이전 "
    "가장 최근 변경. 기준 시각은 트리거 창 window_start, 없으면 incidents.estimated_start_at",
    "baseline.agent_set": "에이전트 평가 대상과 같은 인시던트 집합에서의 기준선",
    "baseline.matched": "연결된 인시던트 전체(폴백 포함)에서의 기준선",
    "fallback_rate": "연결된 인시던트 중 agent_fallback=true 비율",
    "cost": "tool_calls = agent_steps 행 수(행이 없으면 agent_result.usage.calls), "
    "tokens = agent_result.usage 입력+출력(모든 LLM 호출, usage가 없으면 agent_steps 합으로 "
    "대신하고 token_source로 표시), step_tokens = agent_steps 토큰 합(도구 호출 응답만, 최종 결론 "
    "호출 제외), cost_usd = agent_result.usage.cost_usd, duration_sec = agent_steps 첫 호출 → "
    "마지막 호출 "
    "(없으면 incidents.created_at → updated_at, duration_source로 표시)",
    "evidence_accuracy": "consensus 행 중 c1·c2가 모두 예이고 c3·c4 중 하나 이상 예인 비율. "
    "c5는 따로 보고",
}


# ---------- 입력 ----------


@dataclass(frozen=True)
class Change:
    id: int
    kind: str
    changed_at: datetime
    source: str | None = None
    actor: str | None = None


@dataclass(frozen=True)
class RunLabels:
    run: Run
    correct: frozenset[int]  # 정답 변경 id
    decoy: frozenset[int]  # 디코이 변경 id

    @property
    def condition(self) -> str:
        return WITH_DECOY if self.decoy else NO_DECOY


@dataclass
class Incident:
    id: str
    detected_at: datetime
    status: str
    agent_fallback: bool
    agent_result: dict[str, Any] | None
    top1: int | None
    estimated_start_at: datetime | None
    trigger_start: datetime | None  # 트리거 창 window_start (덤프에 있으면)
    created_at: datetime | None
    updated_at: datetime | None
    steps: list[dict[str, Any]] = field(default_factory=list)

    @property
    def candidate_ids(self) -> list[int]:
        cands = (self.agent_result or {}).get("candidates") or []
        return [int(c["change_id"]) for c in sorted(cands, key=lambda c: int(c["rank"]))]

    @property
    def fallback_reason(self) -> str | None:
        return (self.agent_result or {}).get("fallback_reason")


def _ts(value: str | None) -> datetime | None:
    return None if value is None else parse_ts(value)


def load_changes(rows: Iterable[dict[str, Any]]) -> list[Change]:
    return sorted(
        (
            Change(
                id=int(r["id"]),
                kind=r["kind"],
                changed_at=parse_ts(r["changed_at"]),
                source=r.get("source"),
                actor=r.get("actor"),
            )
            for r in rows
        ),
        key=lambda c: (c.changed_at, c.id),
    )


def label_runs(runs: Sequence[Run], events: Iterable[dict[str, Any]]) -> list[RunLabels]:
    """시나리오 회차(대조 제외)에 정답·디코이 변경 id를 붙인다."""
    correct: dict[str, set[int]] = defaultdict(set)
    decoy: dict[str, set[int]] = defaultdict(set)
    for e in events:
        if e.get("version_change_id") is None:
            continue
        target = decoy if e["is_decoy"] else correct
        target[str(e["run_id"])].add(int(e["version_change_id"]))
    return [
        RunLabels(r, frozenset(correct[r.id]), frozenset(decoy[r.id]))
        for r in runs
        if not r.is_control
    ]


def load_incidents(
    rows: Iterable[dict[str, Any]],
    steps: Iterable[dict[str, Any]],
    windows: Iterable[dict[str, Any]],
) -> list[Incident]:
    window_start = {int(w["id"]): parse_ts(w["window_start"]) for w in windows}
    by_incident: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in steps:
        by_incident[str(s["incident_id"])].append(s)
    out = []
    for r in rows:
        iid = str(r["id"])
        trigger = r.get("trigger_window_id")
        out.append(
            Incident(
                id=iid,
                detected_at=parse_ts(r["detected_at"]),
                status=r["status"],
                agent_fallback=bool(r["agent_fallback"]),
                agent_result=r.get("agent_result"),
                top1=None
                if r.get("top1_version_change_id") is None
                else int(r["top1_version_change_id"]),
                estimated_start_at=_ts(r.get("estimated_start_at")),
                trigger_start=None if trigger is None else window_start.get(int(trigger)),
                created_at=_ts(r.get("created_at")),
                updated_at=_ts(r.get("updated_at")),
                steps=sorted(by_incident.get(iid, []), key=lambda s: int(s["step_no"])),
            )
        )
    out.sort(key=lambda i: (i.detected_at, i.id))
    return out


# ---------- 계산 ----------


def match_incident(labels: RunLabels, incidents: Sequence[Incident]) -> Incident | None:
    """회차 구간 안에서 정답 주입 이후 처음 감지된 인시던트."""
    run = labels.run
    assert run.injected_at is not None
    for inc in incidents:  # detected_at 오름차순
        if run.started_at <= inc.detected_at < run.ended_at and inc.detected_at >= run.injected_at:
            return inc
    return None


def classify(change_id: int | None, labels: RunLabels) -> str:
    if change_id is None:
        return NONE
    if change_id in labels.correct:
        return CORRECT
    if change_id in labels.decoy:
        return DECOY
    return OTHER


def rule_based_top1(
    changes: Sequence[Change],
    *,
    scope_start: datetime,
    before: datetime,
    non_cause_kinds: Iterable[str],
) -> int | None:
    """조사 범위 시작 이후, `before` 이전(같은 시각 포함) 가장 최근 변경. 없으면 None."""
    excluded = set(non_cause_kinds)
    pool = [c for c in changes if c.kind not in excluded and scope_start <= c.changed_at <= before]
    latest = max(pool, key=lambda c: (c.changed_at, c.id), default=None)
    return None if latest is None else latest.id


def baseline_top1(inc: Incident, changes: Sequence[Change], cfg: dict[str, Any]) -> dict[str, Any]:
    """두 기준선 정의의 1순위와 보조 기준 시각의 출처."""
    b = cfg["baseline"]
    lookback = timedelta(hours=b["lookback_hours"])
    start_ref = inc.trigger_start or inc.estimated_start_at or inc.detected_at
    start_source = (
        "trigger_window"
        if inc.trigger_start
        else "incident_estimated_start_at"
        if inc.estimated_start_at
        else "detected_at"
    )
    scope_start = start_ref - lookback
    kinds = b["non_cause_kinds"]
    return {
        "detected_at": rule_based_top1(
            changes, scope_start=scope_start, before=inc.detected_at, non_cause_kinds=kinds
        ),
        "estimated_start_at": rule_based_top1(
            changes, scope_start=scope_start, before=start_ref, non_cause_kinds=kinds
        ),
        "start_reference": start_ref,
        "start_reference_source": start_source,
    }


def investigation_cost(inc: Incident) -> dict[str, Any]:
    usage = (inc.agent_result or {}).get("usage") or {}
    # agent_steps에는 도구 호출 응답의 토큰만 남는다. 최종 결론 호출까지 든 토큰은 usage에 있다
    step_in = sum(int(s.get("input_tokens") or 0) for s in inc.steps)
    step_out = sum(int(s.get("output_tokens") or 0) for s in inc.steps)
    if "input_tokens" in usage or "output_tokens" in usage:
        tin = int(usage.get("input_tokens") or 0)
        tout = int(usage.get("output_tokens") or 0)
        token_source = "agent_result.usage"
    else:
        tin, tout, token_source = step_in, step_out, "agent_steps"
    if inc.steps:
        calls = len(inc.steps)
        times = [parse_ts(s["created_at"]) for s in inc.steps]
        duration = (max(times) - min(times)).total_seconds()
        duration_source = "agent_steps"
    else:
        calls = int(usage.get("calls") or 0)
        if inc.created_at is not None and inc.updated_at is not None:
            duration = (inc.updated_at - inc.created_at).total_seconds()
            duration_source = "incident_created_updated"
        else:
            duration, duration_source = None, "unavailable"
    cost = usage.get("cost_usd")
    return {
        "tool_calls": calls,
        "input_tokens": tin,
        "output_tokens": tout,
        "tokens": tin + tout,
        "token_source": token_source,
        "step_input_tokens": step_in,
        "step_output_tokens": step_out,
        "step_tokens": step_in + step_out,
        "cost_usd": None if cost is None else float(cost),
        "duration_sec": duration,
        "duration_source": duration_source,
    }


def assess(
    run_labels: Sequence[RunLabels],
    incidents: Sequence[Incident],
    changes: Sequence[Change],
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """회차별 예측 행 1개."""
    k = int(cfg["top_k"])
    rows = []
    for lab in run_labels:
        run = lab.run
        assert run.injected_at is not None
        inc = match_incident(lab, incidents)
        row: dict[str, Any] = {
            "run_id": run.id,
            "scenario_id": run.scenario_id,
            "seed": run.seed,
            "condition": lab.condition,
            "correct_change_ids": sorted(lab.correct),
            "decoy_change_ids": sorted(lab.decoy),
            "has_correct_change": bool(lab.correct),
            "applied_at": run.injected_at.isoformat(),
            "detected": inc is not None,
            "incident_id": None,
            "state": "undetected",
        }
        if inc is None:
            rows.append(row)
            continue
        cands = inc.candidate_ids
        if inc.agent_fallback:
            state = "fallback"
        elif inc.agent_result is None:
            state = "pending"  # 조사 미완료
        else:
            state = "agent"
        base = baseline_top1(inc, changes, cfg)
        row.update(
            {
                "incident_id": inc.id,
                "state": state,
                "incident_status": inc.status,
                "detected_at": inc.detected_at.isoformat(),
                "delay_min": (inc.detected_at - run.injected_at).total_seconds() / 60,
                "agent_fallback": inc.agent_fallback,
                "fallback_reason": inc.fallback_reason,
                "top1_change_id": inc.top1,
                "top1_outcome": classify(inc.top1, lab),
                "candidate_change_ids": cands,
                f"top{k}_hit": any(c in lab.correct for c in cands[:k]),
                "top1_candidate_mismatch": (cands[0] if cands else None) != inc.top1,
                "baseline": {
                    rule: {"change_id": base[rule], "outcome": classify(base[rule], lab)}
                    for rule in BASELINE_RULES
                },
                "baseline_start_reference": base["start_reference"].isoformat(),
                "baseline_start_reference_source": base["start_reference_source"],
                "cost": investigation_cost(inc),
            }
        )
        if inc.agent_fallback:
            # 폴백 저장값과 재계산 기준선(기본 정의)이 다르면 표시한다(정합성 점검)
            row["fallback_baseline_mismatch"] = inc.top1 != base["detected_at"]
        rows.append(row)
    return rows


# ---------- 집계 ----------


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def _summary(values: Sequence[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return {
        "n": len(values),
        "mean": round(sum(values) / len(values), 4),
        "median": round(median, 4),
        "min": round(ordered[0], 4),
        "max": round(ordered[-1], 4),
        "sum": round(sum(values), 4),
    }


def _outcomes(values: Iterable[str]) -> dict[str, int]:
    counts = Counter(values)
    return {o: counts.get(o, 0) for o in OUTCOMES}


def _cost_block(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    costs = [r["cost"] for r in rows]
    return {
        "incidents": len(costs),
        **{
            key: _summary([float(c[key]) for c in costs if c[key] is not None])
            for key in (
                "tool_calls",
                "input_tokens",
                "output_tokens",
                "tokens",
                "step_tokens",
                "cost_usd",
            )
        },
        "duration_sec": _summary(
            [float(c["duration_sec"]) for c in costs if c["duration_sec"] is not None]
        ),
        "duration_source": dict(Counter(c["duration_source"] for c in costs)),
        "token_source": dict(Counter(c["token_source"] for c in costs)),
    }


def aggregate(rows: Sequence[dict[str, Any]], k: int) -> dict[str, Any]:
    """회차 예측 행 묶음 → 지표 블록."""
    eligible = [r for r in rows if r["has_correct_change"]]
    undetected = [r for r in eligible if not r["detected"]]
    matched = [r for r in eligible if r["detected"]]
    agent = [r for r in matched if r["state"] == "agent"]
    fallback = [r for r in matched if r["state"] == "fallback"]
    pending = [r for r in matched if r["state"] == "pending"]
    all_runs_n = len(agent) + len(undetected)
    top1 = sum(r["top1_outcome"] == CORRECT for r in agent)
    topk = sum(r[f"top{k}_hit"] for r in agent)
    agent_out = _outcomes(r["top1_outcome"] for r in agent)

    baseline: dict[str, Any] = {}
    for rule in BASELINE_RULES:
        rule_block = {}
        for name, group in (("agent_set", agent), ("matched", matched)):
            out = _outcomes(r["baseline"][rule]["outcome"] for r in group)
            rule_block[name] = {
                "n": len(group),
                "top1_correct": out[CORRECT],
                "top1_accuracy": _rate(out[CORRECT], len(group)),
                "outcomes": out,
                "decoy_rate": _rate(out[DECOY], len(group)),
            }
        rule_block["all_runs"] = {
            "n": all_runs_n,
            "top1_accuracy": _rate(rule_block["agent_set"]["top1_correct"], all_runs_n),
        }
        baseline[rule] = rule_block

    return {
        "runs": len(rows),
        "runs_by_condition": dict(sorted(Counter(r["condition"] for r in rows).items())),
        "runs_without_correct_change": len(rows) - len(eligible),
        "detected_runs": len(matched),
        "undetected_runs": len(undetected),
        "agent_runs": len(agent),
        "fallback_runs": len(fallback),
        "pending_runs": len(pending),
        "agent": {
            "n": len(agent),
            "top1_correct": top1,
            "top1_accuracy": _rate(top1, len(agent)),
            f"top{k}_correct": topk,
            f"top{k}_accuracy": _rate(topk, len(agent)),
            "top1_outcomes": agent_out,
            "decoy_rate": _rate(agent_out[DECOY], len(agent)),
            "other_rate": _rate(agent_out[OTHER], len(agent)),
            "all_runs": {
                "n": all_runs_n,
                "top1_accuracy": _rate(top1, all_runs_n),
                f"top{k}_accuracy": _rate(topk, all_runs_n),
            },
            "top1_candidate_mismatch": sum(r["top1_candidate_mismatch"] for r in agent),
        },
        "baseline": baseline,
        "fallback": {
            "incidents": len(matched),
            "fallback": len(fallback),
            "fallback_rate": _rate(len(fallback), len(matched)),
            "reasons": dict(
                sorted(Counter(r["fallback_reason"] or "unknown" for r in fallback).items())
            ),
            "baseline_mismatch": sum(r.get("fallback_baseline_mismatch", False) for r in fallback),
        },
        "cost": {
            "agent": _cost_block(agent),
            "all_investigated": _cost_block(agent + fallback),
        },
    }


# ---------- 근거 정확성 ----------


class RatingError(ValueError):
    pass


def _yes_no(value: str, where: str) -> bool:
    v = (value or "").strip()
    if v == YES:
        return True
    if v == NO:
        return False
    raise RatingError(f"{where}: 값은 '{YES}' 또는 '{NO}'여야 함 (받은 값 {value!r})")


def read_ratings(paths: Sequence[Path]) -> dict[tuple[str, str], dict[str, Any]]:
    """(incident_id, rater) → 판정. 파일 여러 개를 합친다. 중복 행은 거부한다."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            missing = set(RATING_COLUMNS) - set(reader.fieldnames or [])
            if missing:
                raise RatingError(f"{path}: 열 누락 {sorted(missing)}")
            for line, row in enumerate(reader, start=2):
                where = f"{path}:{line}"
                iid, rater = row["incident_id"].strip(), row["rater"].strip()
                if not iid or not rater:
                    raise RatingError(f"{where}: incident_id·rater가 비어 있음")
                key = (iid, rater)
                if key in out:
                    raise RatingError(f"{where}: 같은 incident_id·rater 행이 이미 있음")
                out[key] = {
                    "scenario_id": row["scenario_id"].strip(),
                    **{c: _yes_no(row[c], f"{where} {c}") for c in CHECKLIST_ITEMS},
                    "memo": row.get("memo") or "",
                }
    return out


def evidence_ok(r: dict[str, Any]) -> bool:
    return bool(r["c1"] and r["c2"] and (r["c3"] or r["c4"]))


def _vote(flag: bool) -> str:
    return YES if flag else NO


def evidence_metrics(
    ratings: dict[tuple[str, str], dict[str, Any]], targets: dict[str, str]
) -> dict[str, Any]:
    """targets: 에이전트 평가 대상 incident_id → scenario_id."""
    raters = sorted({r for _, r in ratings if r != CONSENSUS})
    unknown = sorted({i for i, _ in ratings if i not in targets})
    result: dict[str, Any] = {
        "status": CHECKLIST_STATUS,
        "checklist": CHECKLIST,
        "raters": raters,
        "target_incidents": len(targets),
        "unknown_incident_ids": unknown,
    }

    if len(raters) == 2:
        a, b = raters
        both = sorted(i for i in targets if (i, a) in ratings and (i, b) in ratings)
        agreement: dict[str, Any] = {}
        for item in (*CHECKLIST_ITEMS, "composite"):

            def pick(i: str, rater: str, item: str = item) -> bool:
                r = ratings[(i, rater)]
                return evidence_ok(r) if item == "composite" else bool(r[item])

            va = [_vote(pick(i, a)) for i in both]
            vb = [_vote(pick(i, b)) for i in both]
            agreement[item] = {
                "n": len(both),
                "disagreements": sum(x != y for x, y in zip(va, vb, strict=True)),
                "kappa": round(cohens_kappa(va, vb, (YES, NO)), 4) if both else None,
            }
        result["rated_by_both"] = len(both)
        result["agreement"] = agreement
        result["missing_ratings"] = {
            rater: sorted(i for i in targets if (i, rater) not in ratings) for rater in raters
        }
    else:
        result["rated_by_both"] = 0
        result["agreement"] = None
        result["agreement_note"] = f"평가자가 2명이 아님 ({len(raters)}명) — kappa 계산 안 함"

    consensus = {i: ratings[(i, CONSENSUS)] for i in targets if (i, CONSENSUS) in ratings}
    result["consensus_rows"] = len(consensus)
    result["missing_consensus"] = sorted(i for i in targets if i not in consensus)

    def block(ids: Sequence[str]) -> dict[str, Any]:
        ok = sum(evidence_ok(consensus[i]) for i in ids)
        c5 = sum(bool(consensus[i]["c5"]) for i in ids)
        return {
            "n": len(ids),
            "evidence_accurate": ok,
            "evidence_accuracy": _rate(ok, len(ids)),
            "c5_yes": c5,
            "c5_rate": _rate(c5, len(ids)),
            "items_yes": {c: sum(bool(consensus[i][c]) for i in ids) for c in CHECKLIST_ITEMS},
        }

    ids = sorted(consensus)
    result["overall"] = block(ids)
    by_scenario: dict[str, list[str]] = defaultdict(list)
    for i in ids:
        by_scenario[targets[i]].append(i)
    result["by_scenario"] = {s: block(v) for s, v in sorted(by_scenario.items())}
    return result


# ---------- 평가자 자료 ----------


def write_rating_template(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    """에이전트 평가 대상 인시던트 1행씩. rater·c1~c5·memo는 평가자가 채운다."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RATING_COLUMNS)
        writer.writeheader()
        for r in rows:
            writer.writerow({"incident_id": r["incident_id"], "scenario_id": r["scenario_id"]})


def _json_block(value: Any) -> str:
    return "```json\n" + json.dumps(value, ensure_ascii=False, indent=2) + "\n```"


def write_rating_packet(
    path: Path, rows: Sequence[dict[str, Any]], incidents: dict[str, Incident]
) -> None:
    """평가자 판정 자료 — 1순위 후보의 근거와 도구 호출 기록. 정답 여부는 넣지 않는다."""
    lines = [
        "# 과제 D 근거 정확성 판정 자료",
        "",
        f"> {CHECKLIST_STATUS}. 값은 `{YES}` / `{NO}`로 적는다.",
        "",
        *[f"- `{c}` {text}" for c, text in CHECKLIST.items()],
        "",
    ]
    for r in rows:
        inc = incidents[r["incident_id"]]
        result = inc.agent_result or {}
        cands = sorted(result.get("candidates") or [], key=lambda c: int(c["rank"]))
        lines += [
            "---",
            "",
            f"## {inc.id}",
            "",
            f"- scenario_id: `{r['scenario_id']}` / seed: {r['seed']}",
            f"- detected_at: {inc.detected_at.isoformat()}",
            f"- estimated_start_at: {result.get('estimated_start_at')}",
            "",
            "### 1순위 후보",
            "",
            _json_block(cands[0] if cands else None),
            "",
            "### 요약",
            "",
            str(result.get("summary") or ""),
            "",
            "### 도구 호출 기록 (agent_steps)",
            "",
        ]
        for s in inc.steps:
            lines += [
                f"#### {s['step_no']}. `{s['tool_name']}` ({s['created_at']})",
                "",
                "입력",
                "",
                _json_block(s.get("tool_args")),
                "",
                "결과" + (f" — 오류: {s['error_message']}" if s.get("error_message") else ""),
                "",
                _json_block(s.get("tool_result")),
                "",
            ]
        if not inc.steps:
            lines += ["(기록 없음)", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


# ---------- 실행 ----------


def evaluate(
    run_labels: Sequence[RunLabels],
    incidents: Sequence[Incident],
    changes: Sequence[Change],
    degr: dict[str, dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(metrics, 회차별 예측 행)."""
    if not run_labels:
        raise ValueError("지표를 계산할 시나리오 회차가 없음 (mode=experiment, status=COMPLETED)")
    k = int(cfg["top_k"])
    rows = assess(run_labels, incidents, changes, cfg)
    by_scenario = {}
    for scenario in sorted({r["scenario_id"] for r in rows}):
        block = aggregate([r for r in rows if r["scenario_id"] == scenario], k)
        d = degr.get(scenario, {})
        by_scenario[scenario] = {
            "degradation_confirmed": bool(d.get("confirmed")),
            "degradation_status": d.get("status", "not_computed"),
            **block,
        }
    by_condition = {
        cond: aggregate([r for r in rows if r["condition"] == cond], k)
        for cond in sorted({r["condition"] for r in rows})
    }
    limitations = [
        (
            "규칙 기반 기준선은 감지 직전 변경을 고르므로 디코이가 정답보다 앞에 있으면"
            "(디코이 규칙 4) 정답을 고르기 쉽다. 기준선 비교 해석 시 디코이 배치를 함께 본다"
        ),
        "근거 정확성 체크리스트는 E-4 미확정 제안이다",
    ]
    labels = {d.get("label_source") for d in degr.values()}
    if degr and labels != {"stage2_full"}:
        limitations.append(
            "저하 확인: 2단계 전수 채점이 아니어서 최종 라벨로 환각 비율을 계산했다(과제 C와 같은 한계)"
        )
    metrics = {
        "task": "D",
        "experiment": cfg["experiment"],
        "seeds": sorted({lab.run.seed for lab in run_labels}),
        "definitions": DEFINITIONS,
        "top_k": k,
        "data": {
            "runs_by_scenario": dict(sorted(Counter(r["scenario_id"] for r in rows).items())),
            "runs_by_condition": dict(sorted(Counter(r["condition"] for r in rows).items())),
            "incidents_in_dump": len(incidents),
            "version_changes_in_dump": len(changes),
        },
        "degradation": degr,
        "overall": aggregate(rows, k),
        "by_scenario": by_scenario,
        "by_condition": by_condition,
        "evidence": None,
        "limitations": limitations,
    }
    return metrics, rows


def result_dir_name(experiment: str, seeds: Sequence[int], today: date) -> str:
    return f"{today:%Y%m%d}-agent-rca-{experiment}-s{min(seeds)}-{max(seeds)}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--dump", type=Path, default=None, help="기본값: 설정의 dump_dir")
    parser.add_argument(
        "--ratings", type=Path, nargs="*", default=[], help="평가자 CSV (consensus 행 포함 가능)"
    )
    args = parser.parse_args()
    cfg = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    dump = args.dump or Path(cfg["dump_dir"])

    run_rows, event_rows = read_jsonl(dump / "runs.jsonl"), read_jsonl(dump / "events.jsonl")
    runs, excluded = prepare_runs(run_rows, event_rows, cfg["control_scenario"])
    run_labels = label_runs(runs, event_rows)
    if not run_labels:
        raise SystemExit(f"{dump}: 지표를 계산할 시나리오 회차가 없음 (제외 {len(excluded)}건)")
    incidents = load_incidents(
        read_jsonl(dump / "incidents.jsonl"),
        read_jsonl(dump / "agent_steps.jsonl"),
        read_jsonl(dump / "quality_windows.jsonl"),
    )
    changes = load_changes(read_jsonl(dump / "version_changes.jsonl"))
    samples = build_samples(
        read_jsonl(dump / "traces.jsonl"), read_jsonl(dump / "evaluations.jsonl")
    )
    warmup = timedelta(minutes=cfg["warmup_minutes"])
    scenario_runs = [lab.run for lab in run_labels]
    degr = degradation(
        scenario_runs, {r.id: run_samples(r, samples, warmup) for r in scenario_runs}, cfg
    )

    metrics, rows = evaluate(run_labels, incidents, changes, degr, cfg)
    metrics["data"]["excluded_runs"] = [
        e for e in excluded if e["scenario_id"] != cfg["control_scenario"]
    ]
    manifest = dump / "manifest.json"
    metrics["data"]["dump"] = (
        json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else None
    )

    targets = [r for r in rows if r["state"] == "agent"]
    if args.ratings:
        ratings = read_ratings(args.ratings)
        metrics["evidence"] = evidence_metrics(
            ratings, {r["incident_id"]: r["scenario_id"] for r in targets}
        )
        metrics["evidence"]["files"] = [p.name for p in args.ratings]
    else:
        metrics["evidence"] = {"status": CHECKLIST_STATUS, "note": "평가자 CSV 미입력"}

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
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    write_rating_template(pred_dir / "ratings_template.csv", targets)
    write_rating_packet(pred_dir / "rating_packet.md", targets, {i.id: i for i in incidents})
    print(f"결과: {out}")
    print(f"회차별 예측·평가자 양식: {pred_dir}")


if __name__ == "__main__":
    main()
