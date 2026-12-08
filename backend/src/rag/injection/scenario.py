"""주입 시나리오 YAML 읽기·검증 (injection-scenarios.md > 3.1 · 4.1 · 4.2, ADR-026).

- 파일 위치는 `configs/scenarios/SCN-{3자리}-{kebab}.yaml` (api.md > 9.2)
- 시나리오 해시 = 파일 내용 해시(LF 정규화 SHA-256). `injection_runs.scenario_hash`에 남겨
  같은 파일로 재실행했는지 사후 검증한다(9.3 재현성 확인)
- 런타임 교체 키는 `prompt`·`model`·`top_k`·`index_drop_ratio`. `chunk_size`는 재색인이 필요해
  교체하지 않는다. `index_drop_ratio`는 baseline에서 생략할 수 있다(생략 = 0)
- 검증 위반은 `ScenarioError`(사유 목록). 콘솔은 400 `INVALID_REQUEST`로 돌려준다
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.shared.versioning import content_hash

SCENARIO_ID = re.compile(r"^SCN-\d{3}$")
SCENARIO_FILE = re.compile(r"^(SCN-\d{3})-[a-z0-9]+(?:-[a-z0-9]+)*\.ya?ml$")
BASELINE_KEYS = ("prompt", "model", "top_k", "chunk_size")
OPTIONAL_BASELINE_KEYS = ("index_drop_ratio",)  # SCN-005 — 생략하면 0(제외 없음)
CHANGEABLE_KEYS = frozenset({"prompt", "model", "top_k", "index_drop_ratio"})
MIN_NORMAL_MINUTES = 15  # 주입 전 정상 구간 최소 길이 — 짧으면 경고만 (4.2)


class ScenarioError(ValueError):
    """시나리오 파일이 스키마·검증 규칙을 어겼다."""

    def __init__(self, scenario: str, reasons: list[str]) -> None:
        super().__init__(f"{scenario}: " + "; ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class ScenarioEvent:
    at_minute: int
    change: dict[str, Any]
    is_decoy: bool
    note: str = ""


@dataclass(frozen=True)
class Traffic:
    question_set: str
    rps: float
    duration_min: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "question_set": self.question_set,
            "rps": self.rps,
            "duration_min": self.duration_min,
        }


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    title: str
    label: int
    baseline: dict[str, Any]
    traffic: Traffic
    seed: int
    events: tuple[ScenarioEvent, ...]
    content_hash: str
    path: Path
    warnings: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class ConfigCatalog:
    """검증에 쓰는 `configs/` 목록 — 프롬프트·모델 버전 이름과 적재된 청크 크기."""

    prompts: frozenset[str]
    models: frozenset[str]
    chunk_size: int

    @classmethod
    def from_dir(cls, configs_dir: Path, *, chunk_size: int) -> "ConfigCatalog":
        def stems(sub: str, suffixes: set[str]) -> frozenset[str]:
            d = configs_dir / sub
            if not d.is_dir():
                return frozenset()
            return frozenset(p.stem for p in d.iterdir() if p.suffix in suffixes)

        return cls(
            # 채점 프롬프트(judge*)는 서비스 프롬프트가 아니다 (versioning.py와 같은 규칙)
            prompts=frozenset(
                s for s in stems("prompts", {".md", ".txt"}) if not s.startswith("judge")
            ),
            models=stems("models", {".yaml", ".yml"}),
            chunk_size=chunk_size,
        )


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _check_value(key: str, value: Any, catalog: ConfigCatalog, where: str) -> list[str]:
    if key == "prompt" and value not in catalog.prompts:
        return [f"{where}.prompt '{value}' not found in configs/prompts/"]
    if key == "model" and value not in catalog.models:
        return [f"{where}.model '{value}' not found in configs/models/"]
    if key in ("top_k", "chunk_size") and (_int(value) is None or value < 1):
        return [f"{where}.{key} must be a positive integer"]
    if key == "index_drop_ratio" and (
        not isinstance(value, int | float) or isinstance(value, bool) or not 0 <= value < 1
    ):
        return [f"{where}.index_drop_ratio must be within [0, 1)"]
    return []


def parse_scenario(path: Path, catalog: ConfigCatalog) -> Scenario:
    """파일 하나를 읽어 검증한다. 위반이 하나라도 있으면 `ScenarioError`."""
    raw = path.read_bytes()
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ScenarioError(path.name, [f"unreadable: {type(exc).__name__}"]) from exc
    if not isinstance(data, dict):
        raise ScenarioError(path.name, ["top-level must be a mapping"])

    reasons: list[str] = []
    sid = data.get("scenario_id")
    m = SCENARIO_FILE.match(path.name)
    if not isinstance(sid, str) or not SCENARIO_ID.match(sid):
        reasons.append("scenario_id must be SCN-{3 digits}")
    elif m is None or m.group(1) != sid:
        reasons.append(f"scenario_id {sid} does not match file name {path.name}")

    label = data.get("label")
    if label not in (0, 1) or isinstance(label, bool):
        reasons.append("label must be 0 or 1")
    seed = _int(data.get("seed"))
    if seed is None:
        reasons.append("seed must be an integer")

    baseline = data.get("baseline")
    if (
        not isinstance(baseline, dict)
        or not set(BASELINE_KEYS) <= set(baseline)
        or not set(baseline) <= {*BASELINE_KEYS, *OPTIONAL_BASELINE_KEYS}
    ):
        reasons.append(
            f"baseline must have {list(BASELINE_KEYS)} (optional {list(OPTIONAL_BASELINE_KEYS)})"
        )
        baseline = {}
    for key, value in baseline.items():
        reasons += _check_value(key, value, catalog, "baseline")
    if baseline.get("chunk_size") not in (None, catalog.chunk_size):
        reasons.append(
            f"baseline.chunk_size {baseline['chunk_size']} != indexed chunk_size "
            f"{catalog.chunk_size} (re-indexing is not done at runtime)"
        )

    t = data.get("traffic")
    traffic: Traffic | None = None
    if isinstance(t, dict):
        rps, duration = t.get("rps"), _int(t.get("duration_min"))
        if (
            not isinstance(t.get("question_set"), str)
            or not isinstance(rps, int | float)
            or isinstance(rps, bool)
            or rps <= 0
            or duration is None
            or duration < 1
        ):
            reasons.append("traffic needs question_set, rps > 0, duration_min >= 1")
        else:
            traffic = Traffic(str(t["question_set"]), float(rps), duration)
    else:
        reasons.append("traffic must be a mapping")

    events: list[ScenarioEvent] = []
    raw_events = data.get("events")
    if not isinstance(raw_events, list):
        reasons.append("events must be a list")
        raw_events = []
    for i, e in enumerate(raw_events):
        where = f"events[{i}]"
        if not isinstance(e, dict):
            reasons.append(f"{where} must be a mapping")
            continue
        at, change, decoy = _int(e.get("at_minute")), e.get("change"), e.get("is_decoy")
        if at is None or at < 0:
            reasons.append(f"{where}.at_minute must be a non-negative integer")
            continue
        if traffic is not None and at >= traffic.duration_min:
            reasons.append(f"{where}.at_minute {at} >= traffic.duration_min")
        if not isinstance(decoy, bool):
            reasons.append(f"{where}.is_decoy must be a boolean")
        if not isinstance(change, dict) or not change:
            reasons.append(f"{where}.change must be a non-empty mapping")
            continue
        for key, value in change.items():
            if key not in baseline:
                reasons.append(f"{where}.change key '{key}' not in baseline")
            elif key not in CHANGEABLE_KEYS:
                reasons.append(f"{where}.change key '{key}' cannot be changed at runtime")
            else:
                reasons += _check_value(key, value, catalog, f"{where}.change")
        events.append(ScenarioEvent(at, dict(change), bool(decoy), str(e.get("note") or "")))

    minutes = [e.at_minute for e in events]
    if len(minutes) != len(set(minutes)):
        reasons.append("two events share the same at_minute")
    real = sum(1 for e in events if not e.is_decoy)
    if label == 1 and real == 0:
        reasons.append("label 1 needs at least one non-decoy event")
    if label == 0 and real > 0:
        reasons.append("label 0 must not have non-decoy events")

    if reasons:
        raise ScenarioError(path.name, reasons)
    assert traffic is not None and seed is not None and isinstance(sid, str)

    warnings: list[str] = []
    first_real = min((e.at_minute for e in events if not e.is_decoy), default=None)
    if first_real is not None and first_real < MIN_NORMAL_MINUTES:
        warnings.append(f"normal period before injection is {first_real} min (< 15)")
    return Scenario(
        scenario_id=sid,
        title=str(data.get("title") or ""),
        label=int(label),  # type: ignore[arg-type]
        baseline=dict(baseline),
        traffic=traffic,
        seed=seed,
        events=tuple(sorted(events, key=lambda e: e.at_minute)),
        content_hash=content_hash(raw),
        path=path,
        warnings=tuple(warnings),
    )


def scenario_files(scenarios_dir: Path) -> dict[str, Path]:
    """`SCN-xxx` → 파일 경로. 파일 이름 규칙에 맞지 않는 파일은 무시한다."""
    out: dict[str, Path] = {}
    if scenarios_dir.is_dir():
        for p in sorted(scenarios_dir.iterdir()):
            m = SCENARIO_FILE.match(p.name)
            if m and p.is_file():
                out[m.group(1)] = p
    return out


def load_scenario(scenario_id: str, scenarios_dir: Path, catalog: ConfigCatalog) -> Scenario:
    """`SCN-xxx`의 파일을 찾아 검증한다. 파일이 없으면 `LookupError`."""
    path = scenario_files(scenarios_dir).get(scenario_id)
    if path is None:
        raise LookupError(scenario_id)
    return parse_scenario(path, catalog)
