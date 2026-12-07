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


def test_repository_scn001_is_valid() -> None:
    catalog = ConfigCatalog.from_dir(CONFIGS, chunk_size=200)
    scn = load_scenario("SCN-001", CONFIGS / "scenarios", catalog)

    assert scn.label == 1 and scn.seed == 42
    assert [e.at_minute for e in scn.events] == [20, 30]
    assert [e.is_decoy for e in scn.events] == [True, False]
    assert scn.events[1].change == {"prompt": "rag-qa-v1-terse"}
    assert len(scn.content_hash) == 64 and scn.warnings == ()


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
