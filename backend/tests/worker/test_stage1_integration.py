"""1단계 검사 통합 테스트 — PostgreSQL 필요 (`pytest -m integration`).

policies.md > 3.2 "모든 트레이스는 1단계 검사를 거친다(미검사 0건)"를 더미 Detector로 확인한다.
"""

from collections.abc import AsyncIterator, Sequence

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.interfaces.exceptions import DetectorInferenceError, EmbeddingError
from src.interfaces.stubs import StubDetector, ZeroEmbedder
from src.interfaces.types import DetectionResult, EvalInput
from src.shared.config import get_settings
from src.shared.db import create_engine
from src.shared.models import Embedding, EvalJob, Evaluation
from src.worker.loop import WorkerLoop
from src.worker.queue import JobQueue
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
    yield sessionmaker
    await engine.dispose()


def _loop(factory: async_sessionmaker[AsyncSession], handler: Stage1Handler) -> WorkerLoop:
    return WorkerLoop(
        JobQueue(factory, "w1"),
        handler,
        batch_size=16,
        batch_wait_seconds=0,
        poll_interval_seconds=0.01,
        stale_lock_seconds=300,
    )


async def _count(factory: async_sessionmaker[AsyncSession], model: type) -> int:
    async with factory() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def _statuses(factory: async_sessionmaker[AsyncSession]) -> list[str]:
    async with factory() as s:
        return list((await s.execute(select(EvalJob.status).order_by(EvalJob.id))).scalars())


async def test_every_trace_gets_stage1_result(factory: async_sessionmaker[AsyncSession]) -> None:
    for _ in range(20):  # 배치 상한 16을 넘겨 두 배치로 나뉜다
        await add_trace_job(factory)
    loop = _loop(factory, Stage1Handler(factory, StubDetector(0.2), ZeroEmbedder()))

    assert await loop.run_once() == 16
    assert await loop.run_once() == 4

    assert await _statuses(factory) == ["DONE"] * 20
    async with factory() as s:
        evals = (await s.execute(select(Evaluation))).scalars().all()
    assert len(evals) == 20  # 미검사 0건
    assert {(e.stage, e.routed_reason, float(e.score), float(e.cost_usd)) for e in evals} == {
        (1, "none", 0.2, 0.0)
    }
    assert {e.evaluator_key for e in evals} == {"stub-detector-none"}
    assert await _count(factory, Embedding) == 20


async def test_trace_without_answer_fails_without_retry(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_trace_job(factory, answer=None)
    await add_trace_job(factory)

    await _loop(factory, Stage1Handler(factory, StubDetector())).run_once()

    assert await _statuses(factory) == ["FAILED", "DONE"]


class BrokenEmbedder(ZeroEmbedder):
    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbeddingError("model crashed")


async def test_embedding_failure_does_not_block_stage1(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_trace_job(factory)

    await _loop(factory, Stage1Handler(factory, StubDetector(), BrokenEmbedder())).run_once()

    assert await _statuses(factory) == ["DONE"]
    assert (await _count(factory, Evaluation), await _count(factory, Embedding)) == (1, 0)


class BrokenDetector(StubDetector):
    def detect_batch(self, inputs: Sequence[EvalInput]) -> list[DetectionResult]:
        raise DetectorInferenceError("onnx crashed")


async def test_detector_failure_leaves_job_for_retry(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_trace_job(factory)

    await _loop(factory, Stage1Handler(factory, BrokenDetector())).run_once()

    assert await _statuses(factory) == ["PENDING"]
    assert await _count(factory, Evaluation) == 0
