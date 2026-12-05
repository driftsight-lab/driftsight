"""창 집계 입력·baseline 조회·창 기록 — PostgreSQL 필요 (`pytest -m integration`)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.drift import repository as repo
from src.shared.models import QualityWindow
from src.shared.models.enums import EvalLabel, IncidentStatus
from tests.drift.factory import Factory, add_incident, add_scored_trace, add_window, factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)


async def _baseline(factory: Factory, *, size: int = 300) -> list[datetime]:
    async with factory() as s:
        got = await repo.baseline_windows(
            s,
            metric="quality_score",
            detector="fixed_threshold",
            window_sec=size,
            before=T0,
            limit=12,
            min_samples=30,
        )
    return [start for start, _ in got]


async def test_samples_use_started_at_and_score_conversion(factory: Factory) -> None:
    async with factory() as s, s.begin():
        # 09:04 시작, 09:06 평가 → 09:00 창 (8.1-3 비동기 지연)
        await add_scored_trace(
            s, T0 + timedelta(minutes=4), stage1=0.2, evaluated_at=T0 + timedelta(minutes=6)
        )
        # stage 2가 있으면 그 값, 라벨도 stage 2 우선
        await add_scored_trace(
            s,
            T0 + timedelta(minutes=1),
            stage1=0.9,
            stage2=0.3,
            label1=EvalLabel.HALLUCINATED.value,
            label2=EvalLabel.SUPPORTED.value,
        )
        await add_scored_trace(
            s, T0 + timedelta(minutes=2), stage1=0.8, label1=EvalLabel.HALLUCINATED.value
        )
        await add_scored_trace(s, T0 + timedelta(minutes=3), stage1=None)  # 검사 전 → 제외
        await add_scored_trace(s, T0, stage1=0.0)  # 창 시작 포함
        await add_scored_trace(s, T0 + W, stage1=0.0)  # 창 종료 → 다음 창
    async with factory() as s:
        got = await repo.samples(s, T0, T0 + W)
    assert [round(x.quality, 4) for x in got] == [1.0, 0.3, 0.2, 0.8]
    assert [x.hallucinated for x in got] == [False, False, True, False]


async def test_baseline_excludes_small_sample_drift_and_incident_span(factory: Factory) -> None:
    hour_ago = T0 - timedelta(hours=1)
    async with factory() as s, s.begin():
        for i in range(6):  # 08:00 ~ 08:25 정상
            await add_window(s, hour_ago + W * i)
        await add_window(s, hour_ago - W, drift_score=None)  # baseline 부족 보류 → 포함
        await add_window(s, T0 - W * 6, drift_score=None, sample_count=29)  # 표본 부족 → 제외
        trig = await add_window(s, T0 - W * 5, is_drift=True, drift_score=0.5)
        await add_window(s, T0 - W * 4)  # 인시던트 열린 구간
        await add_incident(s, trig, T0 - W * 4)
        await add_window(s, T0 - W * 3, detector="ks_test")  # 다른 판정기
        await add_window(s, T0 - W * 2, size_sec=900)  # 다른 창 길이
        await add_window(s, T0)  # before 이후
    assert await _baseline(factory) == [hour_ago + W * i for i in range(5, -2, -1)]


async def test_baseline_reincludes_after_resolved_and_ignores_dismissed(factory: Factory) -> None:
    async with factory() as s, s.begin():
        trig = await add_window(s, T0 - W * 6, is_drift=True, drift_score=0.5)
        await add_window(s, T0 - W * 5)  # 해결 전 → 제외
        await add_incident(
            s, trig, T0 - W * 5, status=IncidentStatus.RESOLVED.value, resolved_at=T0 - W * 4
        )
        await add_window(s, T0 - W * 4)  # 해결 후 → 포함
        trig2 = await add_window(s, T0 - W * 3, is_drift=True, drift_score=0.5)
        await add_window(s, T0 - W * 2)  # 오탐 종료 인시던트 → 제외하지 않음
        await add_incident(s, trig2, T0 - W * 2, status=IncidentStatus.DISMISSED.value)
    assert await _baseline(factory) == [T0 - W * 2, T0 - W * 4]


async def test_baseline_limit_is_most_recent(factory: Factory) -> None:
    async with factory() as s, s.begin():
        for i in range(15):
            await add_window(s, T0 - W * (i + 1))
    got = await _baseline(factory)
    assert len(got) == 12
    assert got[0] == T0 - W and got[-1] == T0 - W * 12


async def test_insert_window_is_idempotent(factory: Factory) -> None:
    record = repo.WindowRecord(
        metric="quality_score",
        detector_name="fixed_threshold",
        window_start=T0,
        window_end=T0 + W,
        window_size_sec=300,
        sample_count=3,
        mean_score=Decimal("0.5"),
        hallucination_rate=None,
        drift_score=None,
        detector_config={"threshold": 0.3},
        is_drift=False,
        computed_at=T0 + W,
    )
    async with factory() as s, s.begin():
        first = await repo.insert_window(s, record)
        second = await repo.insert_window(s, record)
    assert first is not None and second is None
    async with factory() as s:
        assert await s.scalar(select(func.count()).select_from(QualityWindow)) == 1


async def test_last_recorded_start_is_latest_of_any_pair(factory: Factory) -> None:
    pairs = [("quality_score", "fixed_threshold"), ("hallucination_rate", "fixed_threshold")]
    async with factory() as s:
        assert await repo.last_recorded_start(s, pairs, 300) is None
    async with factory() as s, s.begin():
        await add_window(s, T0)
        await add_window(s, T0 - W, metric="hallucination_rate", mean_score=None)
        await add_window(s, T0 + W, detector="ks_test")  # 설정에 없는 쌍
    async with factory() as s:
        assert await repo.last_recorded_start(s, pairs, 300) == T0
        assert await repo.last_recorded_start(s, pairs, 900) is None
