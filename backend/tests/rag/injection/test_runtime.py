"""런타임 교체 계획·반영 (DB 없이)."""

import pytest

from src.rag.injection.runtime import (
    ActiveConfig,
    InjectionError,
    apply_to_runtime,
    check_applicable,
    plan_change,
)
from src.shared.models.enums import VersionKind
from src.shared.versioning import VersionRef
from tests.rag.injection.helpers import CONFIGS, deployed_snapshots, fake_runtime, versions_from

REFS = {
    "prompt": VersionRef(1, VersionKind.PROMPT, "rag-qa-v1", "h1"),
    "model": VersionRef(2, VersionKind.MODEL, "rag-gen-v1", "h2"),
    "retrieval": VersionRef(3, VersionKind.RETRIEVAL, "rag-retrieval-v1", "h3"),
}


def _deployed() -> ActiveConfig:
    return ActiveConfig(**deployed_snapshots())


def test_prompt_change_plans_file_snapshot() -> None:
    d = _deployed()
    planned = plan_change(d, d, {"prompt": "rag-qa-v1-terse"}, CONFIGS)

    assert list(planned) == ["prompt"]
    assert planned["prompt"].name == "rag-qa-v1-terse"
    assert planned["prompt"].source_path == "configs/prompts/rag-qa-v1-terse.md"


def test_noop_model_has_new_hash_but_same_settings() -> None:
    d = _deployed()
    planned = plan_change(d, d, {"model": "rag-gen-v1-noop"}, CONFIGS)

    assert planned["model"].content_hash != d.model.content_hash
    assert planned["model"].config == d.model.config


def test_noop_prompt_differs_only_by_trailing_blank_line() -> None:
    d = _deployed()
    planned = plan_change(d, d, {"prompt": "rag-qa-v1-noop"}, CONFIGS)

    assert planned["prompt"].content_hash != d.prompt.content_hash
    assert str(planned["prompt"].config["text"]).rstrip() == str(d.prompt.config["text"]).rstrip()


def test_same_content_is_not_a_change() -> None:
    d = _deployed()
    assert plan_change(d, d, {"prompt": "rag-qa-v1", "top_k": 4}, CONFIGS) == {}


def test_top_k_makes_runtime_retrieval_version() -> None:
    d = _deployed()
    planned = plan_change(d, d, {"top_k": 2}, CONFIGS)

    snap = planned["retrieval"]
    assert snap.name == "rag-retrieval-v1@top_k=2"
    assert (
        snap.config["top_k"] == 2 and snap.config["chunk_size"] == d.retrieval.config["chunk_size"]
    )
    # 같은 값이면 매번 같은 해시 (재현성)
    assert plan_change(d, d, {"top_k": 2}, CONFIGS)["retrieval"].content_hash == snap.content_hash
    # 배포 값으로 돌아가면 배포 스냅샷
    active = d.with_("retrieval", snap)
    assert plan_change(active, d, {"top_k": 4}, CONFIGS)["retrieval"] == d.retrieval


def test_index_drop_ratio_makes_runtime_retrieval_version() -> None:
    d = _deployed()
    planned = plan_change(d, d, {"index_drop_ratio": 0.3}, CONFIGS)

    snap = planned["retrieval"]
    assert snap.name == "rag-retrieval-v1@index_drop_ratio=0.3"
    assert snap.config["index_drop_ratio"] == 0.3 and snap.config["top_k"] == 4
    # baseline의 0은 배포 설정과 같다 — 변경이 아니다
    assert plan_change(d, d, {"index_drop_ratio": 0.0, "top_k": 4}, CONFIGS) == {}
    # 0으로 돌아가면 배포 스냅샷
    active = d.with_("retrieval", snap)
    assert plan_change(active, d, {"index_drop_ratio": 0}, CONFIGS)["retrieval"] == d.retrieval


def test_retrieval_keys_stack_on_active_setting() -> None:
    d = _deployed()
    top2 = plan_change(d, d, {"top_k": 2}, CONFIGS)["retrieval"]
    both = plan_change(d.with_("retrieval", top2), d, {"index_drop_ratio": 0.3}, CONFIGS)

    snap = both["retrieval"]
    assert snap.config["top_k"] == 2 and snap.config["index_drop_ratio"] == 0.3
    assert snap.name == "rag-retrieval-v1@index_drop_ratio=0.3,top_k=2"
    # 한 이벤트에 두 키를 함께 바꿔도 같은 버전 하나
    together = plan_change(d, d, {"top_k": 2, "index_drop_ratio": 0.3}, CONFIGS)["retrieval"]
    assert together.content_hash == snap.content_hash


def test_unknown_file_or_key_rejected() -> None:
    d = _deployed()
    with pytest.raises(InjectionError):
        plan_change(d, d, {"prompt": "nope"}, CONFIGS)
    with pytest.raises(InjectionError):
        plan_change(d, d, {"chunk_size": 512}, CONFIGS)


def test_unpriced_model_is_not_applicable() -> None:
    d = _deployed()
    rt = fake_runtime(versions_from(REFS))
    snap = plan_change(d, d, {"model": "rag-gen-v1-noop"}, CONFIGS)["model"]
    bad = type(snap)(
        kind=snap.kind,
        name="x",
        content_hash="0" * 64,
        source_path=snap.source_path,
        config={**snap.config, "model": "unpriced-model"},
    )

    with pytest.raises(InjectionError):
        check_applicable(rt, {"model": bad})
    check_applicable(rt, {"model": snap})  # 단가표에 있는 모델은 통과


def test_apply_updates_template_model_top_k_and_versions() -> None:
    d = _deployed()
    rt = fake_runtime(versions_from(REFS))
    planned = {
        **plan_change(d, d, {"prompt": "rag-qa-v1-terse"}, CONFIGS),
        **plan_change(d, d, {"top_k": 2}, CONFIGS),
    }
    new_refs = {
        "prompt": VersionRef(10, VersionKind.PROMPT, "rag-qa-v1-terse", "x"),
        "retrieval": VersionRef(11, VersionKind.RETRIEVAL, "rag-retrieval-v1@top_k=2", "y"),
    }

    apply_to_runtime(rt, planned, new_refs)

    assert rt.template.name == "rag-qa-v1-terse" and "one short sentence" in rt.template.text
    assert rt.retriever.index.cfg.top_k == 2
    assert rt.retriever.index.cfg.chunk_size == d.retrieval.config["chunk_size"]
    assert rt.versions is not None
    assert rt.versions.prompt.id == 10 and rt.versions.retrieval.id == 11
    assert rt.versions.model.id == 2  # 바꾸지 않은 종류는 그대로


def test_apply_sets_index_drop_ratio() -> None:
    d = _deployed()
    rt = fake_runtime(versions_from(REFS))
    planned = plan_change(d, d, {"index_drop_ratio": 0.3}, CONFIGS)
    ref = VersionRef(12, VersionKind.RETRIEVAL, "rag-retrieval-v1@index_drop_ratio=0.3", "z")

    apply_to_runtime(rt, planned, {"retrieval": ref})

    assert rt.retriever.index.cfg.index_drop_ratio == 0.3
    assert rt.retriever.index.cfg.top_k == 4
