"""지출 합계에 에이전트 비용 포함 (PostgreSQL 필요) — policies.md > 3.8."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text, update

from src.shared.models import Incident
from src.worker.results import total_llm_spend_usd
from tests.drift.factory import Factory, add_incident, add_scored_trace, add_window, factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


async def test_agent_cost_is_part_of_llm_spend(factory: Factory) -> None:
    async with factory() as s, s.begin():
        await add_scored_trace(s, T0, stage1=0.2)
        window = await add_window(s, T0)
        with_cost = await add_incident(s, window, T0)
        await s.execute(
            update(Incident)
            .where(Incident.id == with_cost)
            .values(agent_result={"candidates": [], "usage": {"cost_usd": 0.125}})
        )
        other = await add_window(s, T0, metric="hallucination_rate")
        await add_incident(s, other, T0, metric="hallucination_rate")  # agent_result NULL

    async with factory() as s:
        assert await total_llm_spend_usd(s) == Decimal("0.125")

    async with factory() as s, s.begin():  # 다른 지출 테스트에 남지 않게 비운다
        await s.execute(text("TRUNCATE notifications, agent_steps, incidents CASCADE"))
