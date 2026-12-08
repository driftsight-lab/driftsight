"""RAG 런타임 설정 교체 (ADR-026, injection-scenarios.md > 4.1).

교체 순서는 "계획 → DB 기록 → 메모리 반영"이다. 기록이 실패하면 메모리를 바꾸지 않아,
트레이스에 붙는 버전과 변경 이력이 어긋나지 않는다.

- `prompt`·`model`: `configs/` 파일을 읽어 스냅샷으로 만든다(배포 때 등록된 버전과 같은 해시)
- `top_k`·`index_drop_ratio`: 검색 설정에서 그 값만 바꾼 런타임 버전. 청크는 배포 검색 설정
  버전 것을 계속 쓴다(적재된 청크가 그 버전에 묶여 있다 — erd.md > 5.7). 배포 값으로 돌아가면
  배포 스냅샷을 쓴다. 두 키는 지금 적용된 검색 설정 위에 겹쳐 바꾼다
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


# 런타임 검색 설정 키와 배포 파일에 없을 때의 값(= 바꾸지 않은 상태)
RETRIEVAL_KEYS: dict[str, Any] = {"top_k": None, "index_drop_ratio": 0.0}


def _retrieval_value(key: str, value: Any) -> Any:
    return int(value) if key == "top_k" else float(value)


def _retrieval_snapshot(
    deployed: ConfigSnapshot, active: ConfigSnapshot, overrides: dict[str, Any]
) -> ConfigSnapshot:
    """지금 검색 설정에 `overrides`를 겹친 런타임 버전. 배포 설정과 같아지면 배포 스냅샷."""
    config: dict[str, Any] = {**active.config}
    for key, value in overrides.items():
        config[key] = _retrieval_value(key, value)
    for key, unset in RETRIEVAL_KEYS.items():  # 배포 파일에 없는 키가 기본값이면 지운다
        if key not in deployed.config and config.get(key) == unset:
            config.pop(key, None)
    if config == deployed.config:
        return deployed
    changed = sorted(k for k in config if config[k] != deployed.config.get(k))
    suffix = ",".join(f"{k}={config[k]}" for k in changed)
    canonical = json.dumps(config, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return ConfigSnapshot(
        kind=VersionKind.RETRIEVAL,
        name=f"{deployed.name}@{suffix}"[:100],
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
    snaps: dict[str, ConfigSnapshot] = {}
    retrieval: dict[str, Any] = {}
    for key, value in sorted(change.items()):
        if key in ("prompt", "model"):
            snaps[key] = load_snapshot(_config_file(configs_dir, key, str(value)), root=root)
        elif key in RETRIEVAL_KEYS:
            retrieval[key] = value  # 같은 검색 설정 버전 하나로 합친다
        else:
            raise InjectionError(f"change key '{key}' cannot be applied at runtime")
    if retrieval:
        snaps["retrieval"] = _retrieval_snapshot(deployed.retrieval, active.retrieval, retrieval)
    return {k: s for k, s in snaps.items() if s.content_hash != active.get(k).content_hash}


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
            rt.retriever.index.cfg = replace(
                rt.retriever.index.cfg, top_k=new.top_k, index_drop_ratio=new.index_drop_ratio
            )
        versions = replace(versions, **{kind: refs[kind]})
    rt.versions = versions
