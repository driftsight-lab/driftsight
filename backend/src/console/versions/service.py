"""버전·변경 이력 응답 조립 — api.md > 4.2 · 4.3."""

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import TimeRange, iso
from src.console.responses import page as page_body
from src.console.versions import repository
from src.console.versions.repository import ChangeDetailRow
from src.shared.models import Version

CONFIG_MAX_BYTES = 2048  # api.md > 4.2 — config 2KB


def clip_config(config: dict[str, Any]) -> tuple[dict[str, Any] | str, bool]:
    """2KB 이하면 객체 그대로, 넘으면 직렬화 문자열 앞 2,048바이트(문자 경계 보존)."""
    encoded = json.dumps(config, ensure_ascii=False).encode("utf-8")
    if len(encoded) <= CONFIG_MAX_BYTES:
        return config, False
    return encoded[:CONFIG_MAX_BYTES].decode("utf-8", errors="ignore"), True


def version_body(v: Version) -> dict[str, Any]:
    config, truncated = clip_config(v.config)
    return {
        "versionId": v.id,
        "kind": v.kind,
        "name": v.name,
        "contentHash": v.content_hash,
        "gitCommit": v.git_commit,
        "createdAt": iso(v.created_at),
        "config": config,
        "configTruncated": truncated,
    }


def change_body(c: ChangeDetailRow) -> dict[str, Any]:
    return {
        "changeId": c.id,
        "kind": c.kind,
        "source": c.source,
        "fromVersion": {"id": c.from_id, "name": c.from_name} if c.from_id is not None else None,
        "toVersion": {"id": c.to_id, "name": c.to_name},
        "gitCommit": c.git_commit,
        "actor": c.actor,
        "changedAt": iso(c.changed_at),
    }


async def list_versions(session: AsyncSession, kind: str, *, page: int, size: int) -> Any:
    rows, total = await repository.list_versions(session, kind, page=page, size=size)
    return page_body([version_body(v) for v in rows], page=page, size=size, total=total)


async def list_changes(
    session: AsyncSession, window: TimeRange, kind: str | None, source: str | None
) -> list[dict[str, Any]]:
    return [change_body(c) for c in await repository.list_changes(session, window, kind, source)]
