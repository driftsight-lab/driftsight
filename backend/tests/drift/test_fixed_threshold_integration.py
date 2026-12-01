"""고정 임계값 판정기를 Drift Monitor에 연결 — PostgreSQL 필요 (`pytest -m integration`).

baseline 창의 점수를 트레이스에서 다시 읽어 판정하는지 확인한다(policies.md > 3.4).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from src.drift.detectors import fixed_threshold
from src.drift.monitor import DriftMonitor
from src.drift.settings import DriftSettings
from src.drift.window import Window
from src.shared.models import QualityWindow
from src.shared.models.enums import EvalLabel
from tests.drift.factory import Factory, add_scored_trace, add_window, factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)


async def _prepare(factory: Factory, current_stage1: float, hallucinated: bool) -> None:
    label = EvalLabel.HALLUCINATED.value if hallucinated else EvalLabel.SUPPORTED.value
    async with factory() as s, s.begin():
        for i in range(12):  # 정상 baseline 창 12개, 창마다 5건(품질 0.9)
            start = T0 - W * (i + 1)
            for metric in ("quality_score", "hallucination_rate"):
                await add_window(s, start, metric=metric)
            for k in range(5):
                await add_scored_trace(s, start + timedelta(seconds=k), stage1=0.1)
        for k in range(30):
            await add_scored_trace(
                s, T0 + timedelta(seconds=k), stage1=current_stage1, label1=label
            )


def _monitor(factory: Factory) -> DriftMonitor:
    settings = DriftSettings(database_url="postgresql+asyncpg://u:p@h/db")  # type: ignore[arg-type]
    return DriftMonitor(
        factory,
        [
            fixed_threshold("quality_score", settings),
            fixed_threshold("hallucination_rate", settings),
        ],
        window_sec=300,
        settle_sec=30,
    )


async def _current(factory: Factory) -> dict[str, QualityWindow]:
    async with factory() as s:
        rows = await s.scalars(select(QualityWindow).where(QualityWindow.window_start == T0))
        return {r.metric: r for r in rows}


async def test_quality_drop_and_rate_rise_are_drift(factory: Factory) -> None:
    await _prepare(factory, current_stage1=0.6, hallucinated=True)  # 품질 0.4, 환각 100%
    await _monitor(factory).evaluate(Window(T0, T0 + W))
    rows = await _current(factory)

    q, h = rows["quality_score"], rows["hallucination_rate"]
    assert q.is_drift and float(q.drift_score or 0) == pytest.approx(0.5)
    assert float(q.mean_score or 0) == pytest.approx(0.4)
    assert h.is_drift and float(h.drift_score or 0) == pytest.approx(1.0)
    assert q.detector_config == {"threshold": 0.3}


async def test_normal_window_is_recorded_as_not_drift(factory: Factory) -> None:
    await _prepare(factory, current_stage1=0.15, hallucinated=False)
    await _monitor(factory).evaluate(Window(T0, T0 + W))
    rows = await _current(factory)

    assert not rows["quality_score"].is_drift
    assert float(rows["quality_score"].drift_score or 0) == pytest.approx(0.05)
    assert float(rows["hallucination_rate"].drift_score or 0) == pytest.approx(0.0)
