"""검사 결과 INSERT 통합 테스트 — PostgreSQL(pgvector) 필요 (`pytest -m integration`)."""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import Embedding
from src.worker.results import EmbeddingRow, insert_embeddings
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


async def test_embedding_saved_once_per_trace(factory: async_sessionmaker[AsyncSession]) -> None:
    trace_pk, _ = await add_trace_job(factory)
    row = EmbeddingRow(trace_pk=trace_pk, vector=[1.0] + [0.0] * 383, model_name="m@rev")

    for _ in range(2):  # 재처리해도 한 건만 남는다
        async with factory() as session, session.begin():
            await insert_embeddings(session, [row], utc_now())

    async with factory() as session:
        count = (await session.execute(select(func.count()).select_from(Embedding))).scalar_one()
        saved = (await session.execute(select(Embedding))).scalar_one()
    assert count == 1
    assert (saved.model_name, len(saved.vector), float(saved.vector[0])) == ("m@rev", 384, 1.0)
