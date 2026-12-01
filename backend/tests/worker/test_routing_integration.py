"""라우팅 정책의 원본 — PostgreSQL 필요 (`pytest -m integration`).

policies.md > 3.2: 환경 변수는 초기값, `routing` 변경 이력이 있으면 가장 최근 것이 우선한다.
"""

import hashlib
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.interfaces.stubs import StubDetector
from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import Evaluation, Version, VersionChange
from src.shared.models.enums import ChangeSource, VersionKind
from src.worker.loop import WorkerLoop
from src.worker.queue import JobQueue
from src.worker.router import ThresholdSampleRouter
from src.worker.routing import RoutingPolicy, RoutingStep
from src.worker.stage1 import Stage1Handler
from tests.worker.factory import add_trace_job, reset, upgrade_head

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    get_settings.cache_clear()
    upgrade_head()
    engine = create_engine(get_settings())
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session, session.begin():
        await reset(session)
        await session.execute(text("TRUNCATE versions RESTART IDENTITY CASCADE"))
    yield sessionmaker
    await engine.dispose()


async def _apply(
    factory: async_sessionmaker[AsyncSession], config: dict[str, Any], minutes_ago: int
) -> None:
    """콘솔 정책 적용과 같은 형태로 routing 버전·변경 이력을 남긴다."""
    now = utc_now() - timedelta(minutes=minutes_ago)
    digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    async with factory() as s, s.begin():
        version = Version(
            kind=VersionKind.ROUTING.value,
            name=f"routing-{digest[:8]}",
            content_hash=digest,
            source_path=None,
            git_commit=None,
            config=config,
            created_at=now,
        )
        s.add(version)
        await s.flush()
        s.add(
            VersionChange(
                kind=VersionKind.ROUTING.value,
                from_version_id=None,
                to_version_id=version.id,
                source=ChangeSource.CONSOLE.value,
                git_commit=None,
                actor="test",
                changed_at=now,
            )
        )


async def _reasons_after_one_batch(factory: async_sessionmaker[AsyncSession]) -> list[str]:
    await add_trace_job(factory)
    step = RoutingStep(ThresholdSampleRouter(), RoutingPolicy(0.5, 0.0))
    handler = Stage1Handler(factory, StubDetector(0.7), routing=step)
    loop = WorkerLoop(
        JobQueue(factory, "w1"),
        handler,
        batch_size=16,
        batch_wait_seconds=0,
        poll_interval_seconds=0.01,
        stale_lock_seconds=300,
    )
    await loop.run_once()
    async with factory() as s:
        return list((await s.execute(select(Evaluation.routed_reason))).scalars())


async def test_env_default_applies_without_routing_history(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await _reasons_after_one_batch(factory) == ["threshold"]  # 0.7 >= τ 0.5


async def test_latest_console_change_overrides_env(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await _apply(factory, {"threshold": 0.3, "sample_rate": 0.0}, minutes_ago=10)
    await _apply(factory, {"threshold": 0.9, "sample_rate": 0.0}, minutes_ago=1)

    assert await _reasons_after_one_batch(factory) == ["none"]  # 0.7 < τ 0.9


async def test_broken_routing_version_falls_back_to_env(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await _apply(factory, {"threshold": "high"}, minutes_ago=1)

    assert await _reasons_after_one_batch(factory) == ["threshold"]
