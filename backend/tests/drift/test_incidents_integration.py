"""인시던트 생성·자동 종료 — PostgreSQL 필요 (`pytest -m integration`).

policies.md > 3.4 · 4. 주요 상태 전이(`incidents`).
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.drift import repository as repo
from src.drift.detectors import DetectorBinding
from src.drift.incidents import IncidentResult, IncidentStep
from src.drift.monitor import DriftMonitor, RecordedWindow
from src.drift.window import Window
from src.interfaces.types import DriftVerdict
from src.shared.models import Incident, QualityWindow
from src.shared.models.enums import IncidentStatus
from tests.drift.factory import Factory, add_window, factory
from tests.drift.fakes import FakeDetector

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)
SETTLE = timedelta(seconds=30)
QUALITY = DetectorBinding(FakeDetector("fixed_threshold", "quality_score"))
RATE = DetectorBinding(FakeDetector("fixed_threshold", "hallucination_rate"))


def step(cooldown_min: int = 15) -> IncidentStep:
    return IncidentStep(("fixed_threshold", "quality_score"), cooldown_sec=cooldown_min * 60)


async def judged(
    factory: Factory,
    i: int,
    *,
    drift: bool = False,
    deferred: bool = False,
    binding: DetectorBinding = QUALITY,
    incident_step: IncidentStep | None = None,
) -> IncidentResult:
    """i번째 창을 기록하고 같은 트랜잭션에서 인시던트 단계를 실행한다."""
    start = T0 + W * i
    verdict: DriftVerdict = {
        "is_drift": drift,
        "drift_score": None if deferred else (0.5 if drift else 0.01),
        "deferred": deferred,
        "detail": "",
    }
    async with factory() as s, s.begin():
        row_id = await add_window(
            s,
            start,
            metric=binding.metric,
            is_drift=drift,
            drift_score=verdict["drift_score"],
        )
        record = repo.WindowRecord(
            metric=binding.metric,
            detector_name=binding.name,
            window_start=start,
            window_end=start + W,
            window_size_sec=300,
            sample_count=40,
            mean_score=Decimal("0.5"),
            hallucination_rate=None,
            drift_score=None,
            detector_config=None,
            is_drift=drift,
            computed_at=start + W + SETTLE,
        )
        item = RecordedWindow(row_id, binding, Window(start, start + W), record, verdict)
        return await (incident_step or step()).apply(s, [item])


async def incidents(factory: Factory) -> list[Incident]:
    async with factory() as s:
        return list(await s.scalars(select(Incident).order_by(Incident.detected_at)))


async def test_drift_opens_incident_with_trigger_and_estimated_start(factory: Factory) -> None:
    result = await judged(factory, 0, drift=True)

    (inc,) = await incidents(factory)
    assert result.opened == [inc.id]
    assert inc.status == IncidentStatus.OPEN.value
    assert (inc.metric, inc.detector_name) == ("quality_score", "fixed_threshold")
    assert inc.estimated_start_at == T0
    assert inc.detected_at == T0 + W + SETTLE
    assert not inc.agent_fallback and inc.agent_result is None


async def test_other_pair_only_records(factory: Factory) -> None:
    await judged(factory, 0, drift=True, binding=RATE)
    assert await incidents(factory) == []


async def test_open_incident_blocks_second(factory: Factory) -> None:
    await judged(factory, 0, drift=True)
    result = await judged(factory, 1, drift=True)
    assert result.opened == []
    assert len(await incidents(factory)) == 1


async def test_two_normal_windows_resolve(factory: Factory) -> None:
    await judged(factory, 0, drift=True)
    first = await judged(factory, 1)
    assert first.resolved == []
    second = await judged(factory, 2)

    (inc,) = await incidents(factory)
    assert second.resolved == [inc.id]
    assert inc.status == IncidentStatus.RESOLVED.value
    assert inc.resolved_at == T0 + W * 3 + SETTLE
    assert inc.updated_at == inc.resolved_at


async def test_deferred_window_breaks_recovery(factory: Factory) -> None:
    await judged(factory, 0, drift=True)
    await judged(factory, 1)
    await judged(factory, 2, deferred=True)
    assert (await judged(factory, 3)).resolved == []  # 최근 2개 = 정상·보류
    assert (await judged(factory, 4)).resolved != []


async def test_drift_between_normals_breaks_recovery(factory: Factory) -> None:
    await judged(factory, 0, drift=True)
    await judged(factory, 1)
    await judged(factory, 2, drift=True)
    assert (await judged(factory, 3)).resolved == []
    assert (await judged(factory, 4)).resolved != []


async def test_investigating_incident_also_resolves(factory: Factory) -> None:
    await judged(factory, 0, drift=True)
    async with factory() as s, s.begin():
        (inc,) = list(await s.scalars(select(Incident)))
        inc.status = IncidentStatus.INVESTIGATING.value
    await judged(factory, 1)
    await judged(factory, 2)
    (inc,) = await incidents(factory)
    assert inc.status == IncidentStatus.RESOLVED.value


async def test_cooldown_blocks_recreation_after_resolve(factory: Factory) -> None:
    cooldown = step(cooldown_min=20)
    await judged(factory, 0, drift=True, incident_step=cooldown)  # 감지 09:05:30
    await judged(factory, 1, incident_step=cooldown)
    await judged(factory, 2, incident_step=cooldown)  # 해결
    # 09:20:30 — 감지 후 15분, 쿨다운 20분 안
    assert (await judged(factory, 3, drift=True, incident_step=cooldown)).opened == []
    # 09:25:30 — 정확히 20분이면 쿨다운이 끝난 것으로 본다
    assert (await judged(factory, 4, drift=True, incident_step=cooldown)).opened != []
    assert [i.status for i in await incidents(factory)] == ["RESOLVED", "OPEN"]


async def test_dismissed_incident_counts_for_cooldown(factory: Factory) -> None:
    await judged(factory, 0, drift=True)
    async with factory() as s, s.begin():
        (inc,) = list(await s.scalars(select(Incident)))
        inc.status = IncidentStatus.DISMISSED.value
    assert (await judged(factory, 1, drift=True)).opened == []


async def test_monitor_runs_step_in_window_transaction_then_after_commit(
    factory: Factory,
) -> None:
    calls: list[int] = []

    async def after(recorded: Sequence[RecordedWindow]) -> None:
        async with factory() as s:  # 커밋 뒤라 다른 세션에서 보인다
            calls.append(await s.scalar(select(func.count()).select_from(QualityWindow)) or 0)
        raise RuntimeError("notifier down")  # 실패해도 판정 흐름은 계속

    mon = DriftMonitor(
        factory, [QUALITY], window_sec=300, settle_sec=30, on_recorded=step(), after_commit=after
    )
    recorded = await mon.evaluate(Window(T0, T0 + W))
    assert len(recorded) == 1 and calls == [1]


async def test_failing_step_rolls_back_window(factory: Factory) -> None:
    async def broken(session: AsyncSession, recorded: Sequence[RecordedWindow]) -> None:
        raise RuntimeError("boom")

    mon = DriftMonitor(factory, [QUALITY], window_sec=300, settle_sec=30, on_recorded=broken)
    with pytest.raises(RuntimeError):
        await mon.evaluate(Window(T0, T0 + W))
    async with factory() as s:
        assert await s.scalar(select(func.count()).select_from(QualityWindow)) == 0
