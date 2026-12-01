"""회차 실행 — 완료·중단·복원·고아 정리 (PostgreSQL 필요, integration)."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select, text

from alembic import command
from src.rag.injection.runner import (
    InjectionRunner,
    RunnerBusyError,
    RunNotStartableError,
    abort_orphaned_runs,
)
from src.rag.main import RagRuntime
from src.shared.config import get_settings
from src.shared.db import get_engine, get_sessionmaker
from src.shared.models import InjectionEvent, InjectionRun, VersionChange
from src.shared.models.enums import InjectionStatus
from src.shared.version_registry import sync_versions
from tests.rag.injection.helpers import CONFIGS, deployed_snapshots, fake_runtime, versions_from
from tests.rag.test_generate import FakeClient

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BACKEND = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
BASELINE = {"prompt": "rag-qa-v1", "model": "rag-gen-v1", "top_k": 4, "chunk_size": 200}


@pytest.fixture(autouse=True)
def migrated() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")


@pytest.fixture
def questions(tmp_path: Path) -> Path:
    path = tmp_path / "questions.jsonl"
    path.write_text(
        "\n".join(json.dumps({"question": f"question {i}"}) for i in range(5)), encoding="utf-8"
    )
    return path


async def _no_wait(_: float) -> None:
    await asyncio.sleep(0)


async def _setup(
    events: list[tuple[int, dict[str, Any], bool]], client: FakeClient
) -> tuple[RagRuntime, uuid.UUID]:
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            text(
                "TRUNCATE injection_events, injection_runs, version_changes, versions "
                "RESTART IDENTITY CASCADE"
            )
        )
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
                baseline=BASELINE,
                traffic={"question_set": "q", "rps": 0.05, "duration_min": 1},
                mode="demo",
                status="RUNNING",
                started_at=T0,
                created_at=T0,
            )
        )
        await session.flush()
        session.add_all(
            InjectionEvent(
                run_id=run_id,
                planned_at=T0 + timedelta(seconds=s),
                change=c,
                is_decoy=d,
                created_at=T0,
            )
            for s, c, d in events
        )
    rt = fake_runtime(
        versions_from({k: refs[s.source_path] for k, s in snaps.items()}), client=client
    )
    return rt, run_id


def _runner(rt: RagRuntime, questions: Path) -> InjectionRunner:
    # 시각은 회차 끝 이후로 고정 — 예정 시각 대기가 즉시 끝나고, 트래픽은 대기 없이 보낸다
    return InjectionRunner(
        rt,
        get_sessionmaker(),
        CONFIGS,
        questions,
        now=lambda: T0 + timedelta(minutes=2),
        clock=lambda: 0.0,
        sleep=_no_wait,
    )


async def _run_state(run_id: uuid.UUID) -> tuple[str, list[InjectionEvent], list[VersionChange]]:
    async with get_sessionmaker()() as session:
        run = await session.get(InjectionRun, run_id)
        events = (
            (await session.execute(select(InjectionEvent).order_by(InjectionEvent.id)))
            .scalars()
            .all()
        )
        changes = (
            (
                await session.execute(
                    select(VersionChange)
                    .where(VersionChange.source == "injection")
                    .order_by(VersionChange.id)
                )
            )
            .scalars()
            .all()
        )
    assert run is not None
    return run.status, list(events), list(changes)


async def test_run_completes_applies_events_and_restores(questions: Path) -> None:
    client = FakeClient()
    rt, run_id = await _setup(
        [(0, {"model": "rag-gen-v1-noop"}, True), (10, {"prompt": "rag-qa-v1-terse"}, False)],
        client,
    )
    runner = _runner(rt, questions)

    await runner.start(run_id)
    assert runner.task is not None
    status = await runner.task

    db_status, events, changes = await _run_state(run_id)
    assert status == InjectionStatus.COMPLETED and db_status == "COMPLETED"
    assert all(e.applied_at is not None and e.version_change_id is not None for e in events)
    assert [c.actor for c in changes] == [
        "SCN-001",
        "SCN-001",
        "SCN-001:restore",
        "SCN-001:restore",
    ]
    assert len(client.calls) == 3  # rps 0.05 × 1분
    assert rt.template.name == "rag-qa-v1"  # 회차 후 배포 설정
    await get_engine().dispose()


async def test_failed_injection_aborts_run(questions: Path) -> None:
    rt, run_id = await _setup(
        [(0, {"prompt": "rag-qa-v1-terse"}, False), (10, {"prompt": "missing"}, True)],
        FakeClient(),
    )
    runner = _runner(rt, questions)

    await runner.start(run_id)
    assert runner.task is not None
    status = await runner.task

    db_status, events, changes = await _run_state(run_id)
    assert status == InjectionStatus.ABORTED and db_status == "ABORTED"
    assert events[0].applied_at is not None and events[1].applied_at is None
    assert changes[-1].actor == "SCN-001:restore" and rt.template.name == "rag-qa-v1"
    await get_engine().dispose()


async def test_traffic_requests_are_separate_root_traces(questions: Path) -> None:
    rt, run_id = await _setup([(0, {"model": "rag-gen-v1-noop"}, True)], FakeClient())
    memory = InMemorySpanExporter()
    traced = fake_runtime(rt.versions, memory=memory)
    runner = _runner(traced, questions)
    outer = TracerProvider().get_tracer("t")

    # 회차 시작 요청의 컨텍스트에 스팬이 있어도 트래픽 요청은 각자 루트 트레이스여야 한다
    with outer.start_as_current_span("outer"):
        await runner.start(run_id)
    assert runner.task is not None
    await runner.task

    roots = [s for s in memory.get_finished_spans() if s.name == "rag.request"]
    assert len(roots) == 3
    assert all(s.parent is None for s in roots)
    assert len({s.context.trace_id for s in roots}) == 3
    await get_engine().dispose()


async def test_start_rejects_busy_and_unknown_runs(questions: Path) -> None:
    rt, run_id = await _setup([(0, {"prompt": "rag-qa-v1-terse"}, False)], FakeClient())
    runner = _runner(rt, questions)

    with pytest.raises(RunNotStartableError):
        await runner.start(uuid.uuid4())
    gate = asyncio.Event()

    async def blocked() -> InjectionStatus:
        await gate.wait()
        return InjectionStatus.COMPLETED

    runner.task = asyncio.create_task(blocked())
    with pytest.raises(RunnerBusyError):
        await runner.start(run_id)
    gate.set()
    await runner.task
    await get_engine().dispose()


async def test_orphaned_running_runs_are_aborted_on_startup(questions: Path) -> None:
    _, run_id = await _setup([], FakeClient())

    n = await abort_orphaned_runs(get_sessionmaker(), T0 + timedelta(hours=1))

    db_status, _, _ = await _run_state(run_id)
    assert n == 1 and db_status == "ABORTED"
    await get_engine().dispose()
