"""RAG 런타임 설정 교체 (ADR-026, injection-scenarios.md > 4.1).

교체 순서는 "계획 → DB 기록 → 메모리 반영"이다. 기록이 실패하면 메모리를 바꾸지 않아,
트레이스에 붙는 버전과 변경 이력이 어긋나지 않는다.

- `prompt`·`model`: `configs/` 파일을 읽어 스냅샷으로 만든다(배포 때 등록된 버전과 같은 해시)
- `top_k`: 검색 설정에서 `top_k`만 바꾼 런타임 버전. 청크는 배포 검색 설정 버전 것을 계속 쓴다
  (적재된 청크가 그 버전에 묶여 있다 — erd.md > 5.7). 배포 값으로 돌아가면 배포 스냅샷을 쓴다
"""

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.rag.generate import ModelConfig, PromptTemplate
from src.rag.retrieve import RetrievalConfig
from src.shared.models.enums import VersionKind
from src.shared.versioning import (
    ConfigSnapshot,
    VersionContext,
    VersionRef,
    content_hash,
    load_snapshot,
)

KINDS = ("prompt", "model", "retrieval")
_FILE_DIRS = {"prompt": ("prompts", (".md", ".txt")), "model": ("models", (".yaml", ".yml"))}

if TYPE_CHECKING:  # main이 회차 실행기를 import하므로 순환을 피한다
    from src.rag.main import RagRuntime


class InjectionError(RuntimeError):
    """설정 교체를 적용할 수 없다 — 회차를 `ABORTED`로 끝낸다."""


@dataclass(frozen=True)
class ActiveConfig:
    """현재 RAG에 적용된 설정 스냅샷 3종."""

    prompt: ConfigSnapshot
    model: ConfigSnapshot
    retrieval: ConfigSnapshot

    def get(self, kind: str) -> ConfigSnapshot:
        return getattr(self, kind)  # type: ignore[no-any-return]

    def with_(self, kind: str, snap: ConfigSnapshot) -> "ActiveConfig":
        return replace(self, **{kind: snap})


def _config_file(configs_dir: Path, kind: str, name: str) -> Path:
    sub, suffixes = _FILE_DIRS[kind]
    for suffix in suffixes:
        path = configs_dir / sub / f"{name}{suffix}"
        if path.is_file():
            return path
    raise InjectionError(f"{kind} config '{name}' not found")


def _top_k_snapshot(deployed: ConfigSnapshot, top_k: int) -> ConfigSnapshot:
    if int(deployed.config["top_k"]) == top_k:
        return deployed
    config: dict[str, Any] = {**deployed.config, "top_k": top_k}
    canonical = json.dumps(config, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return ConfigSnapshot(
        kind=VersionKind.RETRIEVAL,
        name=f"{deployed.name}@top_k={top_k}"[:100],
        content_hash=content_hash(canonical),
        source_path=deployed.source_path,
        config=config,
    )


def plan_change(
    active: ActiveConfig,
    deployed: ActiveConfig,
    change: dict[str, Any],
    configs_dir: Path,
) -> dict[str, ConfigSnapshot]:
    """변경 키 → 새 스냅샷. 현재와 내용 해시가 같은 항목은 빼고 돌려준다(변경 아님)."""
    root = configs_dir.resolve().parent
    planned: dict[str, ConfigSnapshot] = {}
    for key, value in sorted(change.items()):
        if key in ("prompt", "model"):
            snap = load_snapshot(_config_file(configs_dir, key, str(value)), root=root)
            kind = key
        elif key == "top_k":
            snap = _top_k_snapshot(deployed.retrieval, int(value))
            kind = "retrieval"
        else:
            raise InjectionError(f"change key '{key}' cannot be applied at runtime")
        if snap.content_hash != active.get(kind).content_hash:
            planned[kind] = snap
    return planned


def check_applicable(rt: "RagRuntime", planned: dict[str, ConfigSnapshot]) -> None:
    """메모리에 반영하기 전에 설정이 유효한지 확인한다(DB 기록 전)."""
    try:
        if "prompt" in planned:
            text = str(planned["prompt"].config["text"])
            if "{question}" not in text:
                raise InjectionError("prompt has no {question} placeholder")
        if "model" in planned:
            cfg = ModelConfig.from_config(planned["model"].config)
            # 단가표에 없는 모델은 비용을 0으로 기록하게 된다 — 교체하지 않는다 (ADR-025)
            rt.generator._price(cfg.model, 0, 0)
        if "retrieval" in planned:
            RetrievalConfig.from_config(planned["retrieval"].config)
    except InjectionError:
        raise
    except Exception as exc:  # noqa: BLE001 — 사유는 예외 타입만 남긴다
        raise InjectionError(f"invalid config: {type(exc).__name__}") from exc


def apply_to_runtime(
    rt: "RagRuntime", planned: dict[str, ConfigSnapshot], refs: dict[str, VersionRef]
) -> None:
    """DB 기록이 끝난 뒤 RAG 메모리 설정과 요청 버전 묶음을 바꾼다."""
    if rt.versions is None:
        raise InjectionError("versions are not registered")
    versions: VersionContext = rt.versions
    for kind, snap in planned.items():
        if kind == "prompt":
            rt.template = PromptTemplate(snap.name, str(snap.config["text"]))
        elif kind == "model":
            rt.generator.model_config = ModelConfig.from_config(snap.config)
        elif kind == "retrieval":
            new = RetrievalConfig.from_config(snap.config)
            rt.retriever.index.cfg = replace(rt.retriever.index.cfg, top_k=new.top_k)
        versions = replace(versions, **{kind: refs[kind]})
    rt.versions = versions
