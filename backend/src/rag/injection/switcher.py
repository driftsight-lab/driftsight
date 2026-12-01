"""주입 설정 교체 서비스 — 계획 → 기록(한 트랜잭션) → RAG 메모리 반영 (ADR-026).

`ConfigSwitcher`는 RAG 프로세스에 하나만 둔다. 지금 적용된 설정(`active`)과 배포 설정
(`deployed`)을 들고 있어, 회차가 끝나면 배포 설정으로 되돌린다.
"""

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.rag.injection.runtime import (
    KINDS,
    ActiveConfig,
    InjectionError,
    apply_to_runtime,
    check_applicable,
    plan_change,
)
from src.rag.injection.store import mark_event_applied, record_changes
from src.shared.versioning import ConfigSnapshot

if TYPE_CHECKING:  # main이 회차 실행기를 import하므로 순환을 피한다
    from src.rag.main import RagRuntime


class ConfigSwitcher:
    def __init__(
        self,
        runtime: "RagRuntime",
        sessions: async_sessionmaker[AsyncSession],
        configs_dir: Path,
    ) -> None:
        if runtime.deployed is None or runtime.versions is None:
            raise InjectionError("RAG runtime has no registered deploy versions")
        self.rt = runtime
        self._sessions = sessions
        self.configs_dir = configs_dir
        self.deployed = ActiveConfig(**{k: runtime.deployed[k] for k in KINDS})
        self.active = self.deployed

    def is_deployed(self) -> bool:
        return all(
            self.active.get(k).content_hash == self.deployed.get(k).content_hash for k in KINDS
        )

    async def _commit(
        self,
        planned: dict[str, ConfigSnapshot],
        *,
        actor: str,
        now: datetime,
        event_id: int | None,
    ) -> int | None:
        check_applicable(self.rt, planned)
        versions = self.rt.versions
        if versions is None:
            raise InjectionError("versions are not registered")
        current = {k: getattr(versions, k).id for k in KINDS}
        async with self._sessions() as session, session.begin():
            refs, change_ids = await record_changes(session, planned, current, actor=actor, now=now)
            linked = change_ids[0] if change_ids else None
            if event_id is not None:
                await mark_event_applied(
                    session, event_id, applied_at=now, version_change_id=linked
                )
        apply_to_runtime(self.rt, planned, refs)
        for kind, snap in planned.items():
            self.active = self.active.with_(kind, snap)
        return linked

    async def apply(
        self,
        change: dict[str, Any],
        *,
        actor: str,
        now: datetime,
        event_id: int | None = None,
    ) -> int | None:
        """변경을 적용하고 이벤트에 연결한 변경 이력 id를 돌려준다(내용이 같으면 None)."""
        try:
            planned = plan_change(self.active, self.deployed, change, self.configs_dir)
        except InjectionError:
            raise
        except Exception as exc:  # noqa: BLE001 — 파일 읽기·파싱 실패
            raise InjectionError(f"cannot plan change: {type(exc).__name__}") from exc
        return await self._commit(planned, actor=actor, now=now, event_id=event_id)

    async def restore(self, *, actor: str, now: datetime) -> None:
        """배포 설정으로 되돌린다. 이미 배포 설정이면 아무것도 기록하지 않는다."""
        planned = {
            k: self.deployed.get(k)
            for k in KINDS
            if self.active.get(k).content_hash != self.deployed.get(k).content_hash
        }
        if planned:
            await self._commit(planned, actor=actor, now=now, event_id=None)
