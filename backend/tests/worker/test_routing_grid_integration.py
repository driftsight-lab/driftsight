"""격자 입력 추출 통합 테스트 — PostgreSQL 필요 (`pytest -m integration`).

1단계와 판정된 2단계(UNVERIFIABLE 제외)가 모두 있는 구간 안 응답만 뽑는다(protocol.md > B-2).
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import Evaluation, Trace
from src.worker.routing_grid import load_rows
from tests.worker.factory import add_trace_job, reset, upgrade_head

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
STAGE1_EVALUATOR = "lettucedetect-onnx-fp32"
STAGE2_EVALUATOR = "claude-sonnet-5-5"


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


async def _evaluate(
    factory: async_sessionmaker[AsyncSession],
    trace_pk: int,
    stage1: float,
    stage2_label: str | None,
    cost: str = "0.002",
) -> None:
    now = utc_now()
    rows = [
        Evaluation(
            trace_pk=trace_pk,
            stage=1,
            evaluator_key=STAGE1_EVALUATOR,
            score=Decimal(str(stage1)),
            label="HALLUCINATED" if stage1 >= 0.5 else "SUPPORTED",
            routed_reason="threshold",
            cost_usd=Decimal("0"),
            latency_ms=10,
            created_at=now,
        )
    ]
    if stage2_label is not None:
        rows.append(
            Evaluation(
                trace_pk=trace_pk,
                stage=2,
                evaluator_key=STAGE2_EVALUATOR,
                score=Decimal("0.2" if stage2_label == "HALLUCINATED" else "1.0"),
                label=stage2_label,
                routed_reason="threshold",
                cost_usd=Decimal(cost),
                latency_ms=900,
                created_at=now,
            )
        )
    async with factory() as session, session.begin():
        session.add_all(rows)


async def test_load_rows_keeps_judged_pairs_in_range(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    hall, _ = await add_trace_job(factory)
    clean, _ = await add_trace_job(factory)
    unverifiable, _ = await add_trace_job(factory)
    stage1_only, _ = await add_trace_job(factory)
    outside, _ = await add_trace_job(factory)
    await _evaluate(factory, hall, 0.91, "HALLUCINATED", "0.004")
    await _evaluate(factory, clean, 0.05, "SUPPORTED")
    await _evaluate(factory, unverifiable, 0.4, "UNVERIFIABLE")
    await _evaluate(factory, stage1_only, 0.3, None)
    await _evaluate(factory, outside, 0.7, "HALLUCINATED")
    now = utc_now()
    async with factory() as session, session.begin():
        await session.execute(
            update(Trace).where(Trace.id == outside).values(started_at=now - timedelta(days=2))
        )
        result = await session.execute(select(Trace.id, Trace.trace_id))
        trace_ids = {pk: tid for pk, tid in result}

    rows = await load_rows(factory, now - timedelta(hours=1), now + timedelta(minutes=1))

    assert [r.trace_id for r in rows] == [trace_ids[hall], trace_ids[clean]]
    assert rows[0].gold_hallucinated is True and rows[0].score == pytest.approx(0.91)
    assert rows[0].stage2_cost_usd == pytest.approx(0.004)
    assert rows[1].gold_hallucinated is False
