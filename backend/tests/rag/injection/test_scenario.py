"""시나리오 YAML 검증 규칙 (injection-scenarios.md > 4.2)."""

from pathlib import Path

import pytest
import yaml

from src.rag.injection.scenario import (
    ConfigCatalog,
    ScenarioError,
    load_scenario,
    parse_scenario,
    scenario_files,
)

REPO = Path(__file__).resolve().parents[4]
CONFIGS = REPO / "configs"
CATALOG = ConfigCatalog(
    prompts=frozenset({"rag-qa-v1", "rag-qa-v1-terse"}),
    models=frozenset({"rag-gen-v1", "rag-gen-v1-noop"}),
    chunk_size=200,
)


def _scenario(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "scenario_id": "SCN-001",
        "title": "t",
        "label": 1,
        "baseline": {"prompt": "rag-qa-v1", "model": "rag-gen-v1", "top_k": 4, "chunk_size": 200},
        "traffic": {"question_set": "msmarco_eval_v1", "rps": 0.5, "duration_min": 90},
        "seed": 42,
        "events": [
            {"at_minute": 20, "change": {"model": "rag-gen-v1-noop"}, "is_decoy": True},
            {"at_minute": 30, "change": {"prompt": "rag-qa-v1-terse"}, "is_decoy": False},
        ],
    }
    base.update(over)
    return base


def _write(tmp_path: Path, data: dict[str, object], name: str = "SCN-001-x.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _reasons(tmp_path: Path, data: dict[str, object], name: str = "SCN-001-x.yaml") -> str:
    with pytest.raises(ScenarioError) as exc:
        parse_scenario(_write(tmp_path, data, name), CATALOG)
    return " | ".join(exc.value.reasons)


KIND = {"prompt": "prompt", "model": "model", "top_k": "retrieval", "index_drop_ratio": "retrieval"}
REPO_SCENARIOS = sorted(scenario_files(CONFIGS / "scenarios"))


def _repo(scenario_id: str):  # type: ignore[no-untyped-def]
    catalog = ConfigCatalog.from_dir(CONFIGS, chunk_size=200)
    return load_scenario(scenario_id, CONFIGS / "scenarios", catalog)


def test_repository_has_runnable_scenarios() -> None:
    # 반복 실행 대상 4종 (injection-scenarios.md > 9.4). SCN-002 보류, SCN-004 제외
    assert REPO_SCENARIOS == ["SCN-000", "SCN-001", "SCN-003", "SCN-005"]


@pytest.mark.parametrize("scenario_id", REPO_SCENARIOS)
def test_repository_scenario_is_valid(scenario_id: str) -> None:
    scn = _repo(scenario_id)
    assert scn.baseline["top_k"] == 4 and scn.baseline["chunk_size"] == 200  # 배포 값
    assert len(scn.content_hash) == 64 and scn.warnings == ()


@pytest.mark.parametrize("scenario_id", [s for s in REPO_SCENARIOS if s != "SCN-000"])
def test_repository_decoys_follow_rule_4(scenario_id: str) -> None:
    """정답 5~15분 전 디코이 1건 이상 + 정답 1분 뒤 다른 종류 디코이 1건 (5.2 규칙 4)."""
    scn = _repo(scenario_id)
    (real,) = [e for e in scn.events if not e.is_decoy]
    decoys = [e for e in scn.events if e.is_decoy]
    before = [e for e in decoys if 5 <= real.at_minute - e.at_minute <= 15]
    after = [e for e in decoys if e.at_minute == real.at_minute + 1]
    assert before and len(after) == 1
    real_kinds = {KIND[k] for k in real.change}
    assert {KIND[k] for k in after[0].change}.isdisjoint(real_kinds)  # 정답을 되돌리지 않는다
    assert all(set(e.change) <= {"prompt", "model"} for e in decoys)  # D-NOOP만


def test_repository_scn001_answer_event() -> None:
    scn = _repo("SCN-001")
    assert scn.label == 1 and scn.seed == 42
    (real,) = [e for e in scn.events if not e.is_decoy]
    assert real.at_minute == 30 and real.change == {"prompt": "rag-qa-v1-terse"}


def test_repository_control_has_no_events() -> None:
    scn = _repo("SCN-000")
    assert scn.label == 0 and scn.events == ()


def test_catalog_excludes_judge_prompts() -> None:
    catalog = ConfigCatalog.from_dir(CONFIGS, chunk_size=200)

    assert "rag-qa-v1" in catalog.prompts
    assert not any(p.startswith("judge") for p in catalog.prompts)


def test_events_are_sorted_and_hash_is_content_hash(tmp_path: Path) -> None:
    data = _scenario(events=list(reversed(_scenario()["events"])))  # type: ignore[call-overload]
    a = parse_scenario(_write(tmp_path, data), CATALOG)

    assert [e.at_minute for e in a.events] == [20, 30]
    b = parse_scenario(_write(tmp_path, data, "SCN-001-y.yaml"), CATALOG)
    assert a.content_hash == b.content_hash


def test_id_must_match_file_name(tmp_path: Path) -> None:
    assert "does not match file name" in _reasons(tmp_path, _scenario(), "SCN-002-x.yaml")


def test_label1_needs_real_event(tmp_path: Path) -> None:
    events = [{"at_minute": 20, "change": {"model": "rag-gen-v1-noop"}, "is_decoy": True}]
    assert "needs at least one non-decoy" in _reasons(tmp_path, _scenario(events=events))


def test_label0_rejects_real_event(tmp_path: Path) -> None:
    assert "label 0 must not have" in _reasons(tmp_path, _scenario(label=0))


def test_label0_with_no_events_is_valid(tmp_path: Path) -> None:
    scn = parse_scenario(_write(tmp_path, _scenario(label=0, events=[])), CATALOG)
    assert scn.events == ()


def test_event_after_duration_rejected(tmp_path: Path) -> None:
    events = [{"at_minute": 90, "change": {"prompt": "rag-qa-v1-terse"}, "is_decoy": False}]
    assert ">= traffic.duration_min" in _reasons(tmp_path, _scenario(events=events))


def test_change_key_must_be_in_baseline(tmp_path: Path) -> None:
    events = [{"at_minute": 30, "change": {"temperature": 1}, "is_decoy": False}]
    assert "not in baseline" in _reasons(tmp_path, _scenario(events=events))


def test_chunk_size_change_rejected(tmp_path: Path) -> None:
    events = [{"at_minute": 30, "change": {"chunk_size": 512}, "is_decoy": False}]
    assert "cannot be changed at runtime" in _reasons(tmp_path, _scenario(events=events))


def test_baseline_chunk_size_must_match_index(tmp_path: Path) -> None:
    baseline = {"prompt": "rag-qa-v1", "model": "rag-gen-v1", "top_k": 4, "chunk_size": 512}
    assert "re-indexing" in _reasons(tmp_path, _scenario(baseline=baseline))


def test_unknown_config_version_rejected(tmp_path: Path) -> None:
    events = [{"at_minute": 30, "change": {"prompt": "qa-v9"}, "is_decoy": False}]
    assert "not found in configs/prompts/" in _reasons(tmp_path, _scenario(events=events))


def test_duplicate_minute_rejected(tmp_path: Path) -> None:
    events = [
        {"at_minute": 30, "change": {"model": "rag-gen-v1-noop"}, "is_decoy": True},
        {"at_minute": 30, "change": {"prompt": "rag-qa-v1-terse"}, "is_decoy": False},
    ]
    assert "same at_minute" in _reasons(tmp_path, _scenario(events=events))


def test_short_normal_period_is_warning_only(tmp_path: Path) -> None:
    events = [{"at_minute": 5, "change": {"top_k": 2}, "is_decoy": False}]
    scn = parse_scenario(_write(tmp_path, _scenario(events=events)), CATALOG)
    assert scn.warnings and "< 15" in scn.warnings[0]


def test_missing_seed_and_bad_traffic(tmp_path: Path) -> None:
    reasons = _reasons(tmp_path, _scenario(seed="x", traffic={"rps": 0}))
    assert "seed must be an integer" in reasons and "traffic needs" in reasons


def test_index_drop_ratio_is_optional_baseline_key(tmp_path: Path) -> None:
    data = _scenario(
        baseline={
            "prompt": "rag-qa-v1",
            "model": "rag-gen-v1",
            "top_k": 4,
            "chunk_size": 200,
            "index_drop_ratio": 0.0,
        },
        events=[
            {"at_minute": 25, "change": {"model": "rag-gen-v1-noop"}, "is_decoy": True},
            {"at_minute": 30, "change": {"index_drop_ratio": 0.3}, "is_decoy": False},
        ],
    )
    scn = parse_scenario(_write(tmp_path, data), CATALOG)
    assert scn.baseline["index_drop_ratio"] == 0.0
    assert scn.events[1].change == {"index_drop_ratio": 0.3}


def test_index_drop_ratio_range_and_unknown_baseline_key(tmp_path: Path) -> None:
    base = {"prompt": "rag-qa-v1", "model": "rag-gen-v1", "top_k": 4, "chunk_size": 200}
    bad = _scenario(
        baseline={**base, "index_drop_ratio": 0.0},
        events=[{"at_minute": 30, "change": {"index_drop_ratio": 1.0}, "is_decoy": False}],
    )
    assert "index_drop_ratio must be within [0, 1)" in _reasons(tmp_path, bad)
    assert "baseline must have" in _reasons(tmp_path, _scenario(baseline={**base, "log_level": 1}))
    # baseline에 없으면 바꿀 수 없다 (4.2)
    no_key = _scenario(
        events=[{"at_minute": 30, "change": {"index_drop_ratio": 0.3}, "is_decoy": False}]
    )
    assert "not in baseline" in _reasons(tmp_path, no_key)


def test_scenario_files_skips_other_names(tmp_path: Path) -> None:
    _write(tmp_path, _scenario())
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "scn-002.yaml").write_text("x")

    assert list(scenario_files(tmp_path)) == ["SCN-001"]
    with pytest.raises(LookupError):
        load_scenario("SCN-009", tmp_path, CATALOG)
