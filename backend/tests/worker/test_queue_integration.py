"""검사 작업 큐 통합 테스트 — PostgreSQL 필요 (`pytest -m integration`).

policies.md > 4. 주요 상태 전이(`eval_jobs`)를 실제 DB에서 확인한다.
"""

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import EvalJob
from src.worker.queue import JobError, JobQueue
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
    yield sessionmaker
    await engine.dispose()


async def _job(factory: async_sessionmaker[AsyncSession], job_id: int) -> EvalJob:
    async with factory() as session:
        return (await session.execute(select(EvalJob).where(EvalJob.id == job_id))).scalar_one()


async def test_claim_marks_running_and_counts_attempt(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    _, job_id = await add_trace_job(factory)
    now = utc_now()

    jobs = await JobQueue(factory, "w1").claim(16, now)

    assert [j.id for j in jobs] == [job_id]
    row = await _job(factory, job_id)
    assert (row.status, row.attempts, row.locked_by) == ("RUNNING", 1, "w1")


async def test_two_workers_never_claim_same_job(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    ids = {(await add_trace_job(factory))[1] for _ in range(5)}
    now = utc_now()

    first = await JobQueue(factory, "w1").claim(3, now)
    second = await JobQueue(factory, "w2").claim(16, now)

    assert len(first) == 3
    assert {j.id for j in first} | {j.id for j in second} == ids
    assert not {j.id for j in first} & {j.id for j in second}


async def test_skips_jobs_waiting_for_backoff(factory: async_sessionmaker[AsyncSession]) -> None:
    await add_trace_job(factory, available_at=utc_now() + timedelta(minutes=1))

    assert await JobQueue(factory, "w1").claim(16, utc_now()) == []


async def test_settle_done_and_retry(factory: async_sessionmaker[AsyncSession]) -> None:
    _, ok_id = await add_trace_job(factory)
    _, bad_id = await add_trace_job(factory)
    queue = JobQueue(factory, "w1")
    now = utc_now()
    jobs = await queue.claim(16, now)

    await queue.settle(jobs, {bad_id: JobError("boom")}, now)

    ok, bad = await _job(factory, ok_id), await _job(factory, bad_id)
    assert ok.status == "DONE"
    assert (bad.status, bad.last_error, bad.locked_at) == ("PENDING", "boom", None)
    assert bad.available_at == now + timedelta(seconds=2)


async def test_fails_after_three_retries(factory: async_sessionmaker[AsyncSession]) -> None:
    _, job_id = await add_trace_job(factory)
    queue = JobQueue(factory, "w1")
    now = utc_now()
    for _ in range(4):
        jobs = await queue.claim(16, now)
        await queue.fail(jobs, JobError("boom"), now)
        now += timedelta(seconds=60)

    row = await _job(factory, job_id)
    assert (row.status, row.attempts) == ("FAILED", 4)


async def test_input_error_fails_without_retry(factory: async_sessionmaker[AsyncSession]) -> None:
    _, job_id = await add_trace_job(factory)
    queue = JobQueue(factory, "w1")
    now = utc_now()
    jobs = await queue.claim(16, now)

    await queue.fail(jobs, JobError("empty answer", retryable=False), now)

    assert (await _job(factory, job_id)).status == "FAILED"


async def test_settle_rolls_back_when_save_fails(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    _, job_id = await add_trace_job(factory)
    queue = JobQueue(factory, "w1")
    now = utc_now()
    jobs = await queue.claim(16, now)

    async def broken_save(session: AsyncSession) -> None:
        raise RuntimeError("insert failed")

    with pytest.raises(RuntimeError):
        await queue.settle(jobs, {}, now, save=broken_save)

    assert (await _job(factory, job_id)).status == "RUNNING"
