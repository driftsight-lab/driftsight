"""감시·실험·계정 스키마 통합 테스트 — PostgreSQL(pgvector) 필요 (`pytest -m integration`).

erd.md > 7. 정합성 규칙 중 DB 제약으로 막는 항목(중복 인시던트·중복 알림·FK)을 실제 DB로 확인한다.
"""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from alembic import command
from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import Incident, Notification, QualityWindow

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
OPS_TABLES = (
    "quality_windows",
    "incidents",
    "agent_steps",
    "notifications",
    "injection_runs",
    "injection_events",
    "users",
    "sessions",
)


def _alembic(direction: str, target: str) -> None:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
    getattr(command, direction)(config, target)


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    get_settings.cache_clear()
    _alembic("upgrade", "head")
    engine = create_engine(get_settings())
    yield engine
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE notifications, agent_steps, incidents, quality_windows"))
    await engine.dispose()


async def _window(session: AsyncSession) -> QualityWindow:
    now = utc_now()
    window = QualityWindow(
        metric="quality_score",
        window_start=now,
        window_end=now,
        window_size_sec=300,
        sample_count=30,
        detector_name="fixed_threshold",
        is_drift=True,
        computed_at=now,
    )
    session.add(window)
    await session.flush()
    return window


def _incident(window_id: int, status: str = "OPEN") -> Incident:
    now = utc_now()
    return Incident(
        id=uuid.uuid4(),
        metric="quality_score",
        detector_name="fixed_threshold",
        trigger_window_id=window_id,
        detected_at=now,
        status=status,
        agent_fallback=False,
        created_at=now,
    )


async def test_ops_tables_created(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        found = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM pg_tables WHERE schemaname='public' "
                    "AND tablename = ANY(:names)"
                ),
                {"names": list(OPS_TABLES)},
            )
        ).scalar_one()
    assert found == len(OPS_TABLES)


async def test_second_open_incident_for_same_metric_rejected(engine: AsyncEngine) -> None:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session, session.begin():
        window = await _window(session)
        session.add(_incident(window.id))

    with pytest.raises(IntegrityError, match="uq_incidents_open_metric"):
        async with session_factory() as session, session.begin():
            session.add(_incident(window.id, status="INVESTIGATING"))


async def test_closed_incident_does_not_block_new_one(engine: AsyncEngine) -> None:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session, session.begin():
        window = await _window(session)
        session.add(_incident(window.id, status="RESOLVED"))
        session.add(_incident(window.id, status="OPEN"))

    async with session_factory() as session:
        count = (await session.execute(text("SELECT count(*) FROM incidents"))).scalar_one()
    assert count == 2


async def test_duplicate_notification_per_channel_rejected(engine: AsyncEngine) -> None:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session, session.begin():
        window = await _window(session)
        incident = _incident(window.id)
        session.add(incident)
        await session.flush()
        incident_id = incident.id

    def _notification() -> Notification:
        return Notification(
            incident_id=incident_id,
            channel="slack",
            dedup_key="quality_score:fixed_threshold:2026120100",
            status="PENDING",
            payload={},
            created_at=utc_now(),
        )

    async with session_factory() as session, session.begin():
        session.add(_notification())
    with pytest.raises(IntegrityError, match="uq_notifications_incident_channel"):
        async with session_factory() as session, session.begin():
            session.add(_notification())


async def test_trace_injection_run_foreign_key_enforced(engine: AsyncEngine) -> None:
    now = utc_now()
    with pytest.raises(IntegrityError, match="fk_traces_injection_run_id"):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO traces (trace_id, service_name, question, provider, model_name, "
                    "input_tokens, output_tokens, cost_usd, latency_ms, injection_run_id, status, "
                    "started_at, ended_at, created_at) VALUES (:tid, 'rag', 'q', 'anthropic', "
                    "'claude', 0, 0, 0, 0, :run, 'OK', :now, :now, :now)"
                ),
                {"tid": uuid.uuid4().hex, "run": uuid.uuid4(), "now": now},
            )


async def test_agent_role_reads_new_tables_only(engine: AsyncEngine) -> None:
    # 리비전 0e3ff8a88e42의 기본 권한으로 새 테이블에도 SELECT만 붙는다 (8.2-10)
    async with engine.connect() as conn:
        for table in OPS_TABLES:
            can_select, can_insert = (
                await conn.execute(
                    text(
                        "SELECT has_table_privilege('driftsight_ro', :t, 'SELECT'), "
                        "has_table_privilege('driftsight_ro', :t, 'INSERT')"
                    ),
                    {"t": table},
                )
            ).one()
            assert can_select, table
            assert not can_insert, table
