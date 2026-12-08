"""설정 교체 + 변경 이력 + 주입 이벤트 기록 (PostgreSQL 필요, integration)."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import select, text

from alembic import command
from src.rag.injection.runtime import InjectionError
from src.rag.injection.switcher import ConfigSwitcher
from src.shared.config import get_settings
from src.shared.db import get_engine, get_sessionmaker
from src.shared.models import InjectionEvent, InjectionRun, VersionChange
from src.shared.version_registry import sync_versions
from tests.rag.injection.helpers import CONFIGS, deployed_snapshots, fake_runtime, versions_from

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BACKEND = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def migrated() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")


async def _truncate() -> None:
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            text(
                "TRUNCATE injection_events, injection_runs, version_changes, versions "
                "RESTART IDENTITY CASCADE"
            )
        )


async def _setup() -> tuple[ConfigSwitcher, uuid.UUID, list[int]]:
    await _truncate()
    snaps = deployed_snapshots()
    async with get_sessionmaker()() as session, session.begin():
        refs = await sync_versions(session, snaps.values(), actor="rag", now=T0)
        run_id = uuid.uuid4()
        session.add(
            InjectionRun(
                id=run_id,
                scenario_id="SCN-001",
                scenario_hash="0" * 64,
                seed=42,
                baseline={},
                traffic={},
                mode="experiment",
                status="RUNNING",
                started_at=T0,
                created_at=T0,
            )
        )
        await session.flush()  # 관계 매핑이 없어 회차 INSERT를 먼저 내보낸다 (FK)
        events = [
            InjectionEvent(
                run_id=run_id,
                planned_at=T0 + timedelta(minutes=m),
                change=c,
                is_decoy=d,
                created_at=T0,
            )
            for m, c, d in [
                (20, {"model": "rag-gen-v1-noop"}, True),
                (30, {"prompt": "rag-qa-v1-terse"}, False),
            ]
        ]
        session.add_all(events)
        await session.flush()
        event_ids = [e.id for e in events]
    by_kind = {k: refs[s.source_path] for k, s in snaps.items()}
    rt = fake_runtime(versions_from(by_kind))
    return ConfigSwitcher(rt, get_sessionmaker(), CONFIGS), run_id, event_ids


async def test_apply_records_injection_change_and_event() -> None:
    switcher, _, (decoy_id, real_id) = await _setup()
    deploy_prompt_id = switcher.rt.versions.prompt.id  # type: ignore[union-attr]

    decoy_change = await switcher.apply(
        {"model": "rag-gen-v1-noop"}, actor="SCN-001", now=T0, event_id=decoy_id
    )
    real_change = await switcher.apply(
        {"prompt": "rag-qa-v1-terse"},
        actor="SCN-001",
        now=T0 + timedelta(minutes=10),
        event_id=real_id,
    )

    async with get_sessionmaker()() as session:
        changes = (
            (
                await session.execute(
                    select(VersionChange).where(VersionChange.source == "injection")
                )
            )
            .scalars()
            .all()
        )
        events = {e.id: e for e in (await session.execute(select(InjectionEvent))).scalars().all()}
    assert [c.kind for c in changes] == ["model", "prompt"]
    assert all(c.actor == "SCN-001" for c in changes)
    prompt_change = changes[1]
    assert prompt_change.id == real_change and prompt_change.from_version_id == deploy_prompt_id
    assert events[decoy_id].version_change_id == decoy_change
    assert events[real_id].applied_at == T0 + timedelta(minutes=10)
    assert switcher.rt.versions is not None
    assert switcher.rt.versions.prompt.id == prompt_change.to_version_id
    assert switcher.rt.template.name == "rag-qa-v1-terse"
    await get_engine().dispose()


async def test_index_drop_ratio_is_recorded_as_retrieval_change() -> None:
    """SCN-005: 문서 제외 비율도 런타임 검색 설정 버전으로 기록된다(IS-6 안 A)."""
    switcher, _, (_, real_id) = await _setup()
    deploy_retrieval_id = switcher.rt.versions.retrieval.id  # type: ignore[union-attr]

    change_id = await switcher.apply(
        {"index_drop_ratio": 0.3}, actor="SCN-005", now=T0, event_id=real_id
    )

    async with get_sessionmaker()() as session:
        change = await session.get(VersionChange, change_id)
        event = await session.get(InjectionEvent, real_id)
    assert change is not None and change.kind == "retrieval" and change.source == "injection"
    assert change.from_version_id == deploy_retrieval_id
    assert event is not None and event.version_change_id == change_id
    assert switcher.rt.retriever.index.cfg.index_drop_ratio == 0.3
    await switcher.restore(actor="SCN-005:restore", now=T0 + timedelta(minutes=60))
    assert switcher.rt.retriever.index.cfg.index_drop_ratio == 0.0
    await get_engine().dispose()


async def test_restore_returns_to_deploy_and_records_it() -> None:
    switcher, _, (_, real_id) = await _setup()
    deploy_prompt_id = switcher.rt.versions.prompt.id  # type: ignore[union-attr]
    await switcher.apply({"prompt": "rag-qa-v1-terse"}, actor="SCN-001", now=T0, event_id=real_id)

    await switcher.restore(actor="SCN-001:restore", now=T0 + timedelta(minutes=60))
    await switcher.restore(
        actor="SCN-001:restore", now=T0 + timedelta(minutes=61)
    )  # 두 번째는 무기록

    async with get_sessionmaker()() as session:
        restores = (
            (
                await session.execute(
                    select(VersionChange).where(VersionChange.actor == "SCN-001:restore")
                )
            )
            .scalars()
            .all()
        )
    assert len(restores) == 1 and restores[0].to_version_id == deploy_prompt_id
    assert switcher.is_deployed() and switcher.rt.template.name == "rag-qa-v1"
    await get_engine().dispose()


async def test_failed_change_writes_nothing_and_keeps_runtime() -> None:
    switcher, _, (decoy_id, _) = await _setup()
    before = switcher.rt.versions

    with pytest.raises(InjectionError):
        await switcher.apply({"prompt": "missing"}, actor="SCN-001", now=T0, event_id=decoy_id)

    async with get_sessionmaker()() as session:
        n = (
            await session.execute(
                text("SELECT count(*) FROM version_changes WHERE source = 'injection'")
            )
        ).scalar_one()
        applied = (
            await session.execute(
                select(InjectionEvent.applied_at).where(InjectionEvent.id == decoy_id)
            )
        ).scalar_one()
    assert n == 0 and applied is None and switcher.rt.versions == before
    await get_engine().dispose()
