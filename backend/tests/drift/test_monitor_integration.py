"""Drift Monitor 판정 루프 — PostgreSQL 필요 (`pytest -m integration`).

test-plan.md > 8.2-8 판정기 3종 동일 창 독립 기록, policies.md > 3.4 보류 규칙.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.drift.detectors import DetectorBinding
from src.drift.embedding_distance import EmbeddingDistanceDetector
from src.drift.monitor import DriftMonitor, RecordedWindow
from src.drift.window import Window
from src.shared.models import QualityWindow
from tests.drift.factory import Factory, add_embedding, add_scored_trace, add_window, factory
from tests.drift.fakes import FakeDetector

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
__all__ = ["factory"]

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
W = timedelta(minutes=5)
WIN = Window(T0, T0 + W)


def monitor(factory: Factory, *detectors: FakeDetector, **kw: object) -> DriftMonitor:
    return DriftMonitor(
        factory,
        [DetectorBinding(d) for d in detectors],
        window_sec=300,
        settle_sec=30,
        **kw,  # type: ignore[arg-type]
    )


async def fill(factory: Factory, count: int, *, start: datetime = T0) -> None:
    async with factory() as s, s.begin():
        for i in range(count):
            await add_scored_trace(s, start + timedelta(seconds=i), stage1=0.1)


async def baseline(factory: Factory, *pairs: tuple[str, str], n: int = 12) -> None:
    async with factory() as s, s.begin():
        for name, metric in pairs:
            for i in range(n):
                await add_window(s, T0 - W * (i + 1), metric=metric, detector=name)


async def rows(factory: Factory) -> list[QualityWindow]:
    async with factory() as s:
        result = await s.scalars(
            select(QualityWindow).order_by(QualityWindow.window_start, QualityWindow.id)
        )
        return list(result)


async def test_three_detectors_record_same_window_independently(factory: Factory) -> None:
    """8.2-8: 같은 창에 판정기 3종이 각각 1행."""
    dets = [
        FakeDetector("fixed_threshold", is_drift=True, score=0.4),
        FakeDetector("ks_test", score=0.02),
        FakeDetector("embedding_distance", score=0.05),
    ]
    await baseline(factory, *[(d.name, "quality_score") for d in dets])
    await fill(factory, 30)
    recorded = await monitor(factory, *dets).evaluate(WIN)

    assert len(recorded) == 3
    new = [r for r in await rows(factory) if r.window_start == T0]
    assert sorted(r.detector_name for r in new) == [
        "embedding_distance",
        "fixed_threshold",
        "ks_test",
    ]
    assert all(r.metric == "quality_score" and r.window_size_sec == 300 for r in new)
    by_name = {r.detector_name: r for r in new}
    assert by_name["fixed_threshold"].is_drift and not by_name["ks_test"].is_drift
    # 판정기마다 12개 baseline을 받고, 점수는 다시 읽은 값(빈 창 → 빈 목록)
    current, base, _ = dets[0].calls[0]
    assert current["sample_count"] == 30 and len(base) == 12


async def test_small_sample_is_deferred_without_calling_detector(factory: Factory) -> None:
    det = FakeDetector(is_drift=True, score=0.9)
    await baseline(factory, (det.name, det.required_metric))
    await fill(factory, 29)
    await monitor(factory, det).evaluate(WIN)

    (row,) = [r for r in await rows(factory) if r.window_start == T0]
    assert (row.sample_count, row.is_drift, row.drift_score) == (29, False, None)
    assert row.mean_score is not None  # 집계값은 남긴다
    assert det.calls == []


async def test_short_baseline_is_deferred(factory: Factory) -> None:
    det = FakeDetector(is_drift=True, score=0.9)
    await baseline(factory, (det.name, det.required_metric), n=11)
    await fill(factory, 30)
    await monitor(factory, det).evaluate(WIN)

    (row,) = [r for r in await rows(factory) if r.window_start == T0]
    assert (row.is_drift, row.drift_score) == (False, None)
    assert det.calls == []


async def test_deferred_windows_fill_baseline_on_fresh_db(factory: Factory) -> None:
    # 판정 기록이 없는 환경: 앞선 12개 창이 모두 baseline 부족으로 보류돼도 baseline이 된다
    det = FakeDetector(is_drift=False, score=0.01)
    async with factory() as s, s.begin():
        for i in range(12):
            await add_window(s, T0 - W * (i + 1), metric=det.required_metric, drift_score=None)
    await fill(factory, 30)
    await monitor(factory, det).evaluate(WIN)

    (row,) = [r for r in await rows(factory) if r.window_start == T0]
    assert row.drift_score is not None
    assert len(det.calls) == 1


async def test_detector_input_error_skips_only_that_pair(factory: Factory) -> None:
    ok = FakeDetector("fixed_threshold", score=0.01)
    broken = FakeDetector("embedding_distance", "embedding_distance", raises=True)
    await baseline(factory, (ok.name, ok.required_metric), (broken.name, broken.required_metric))
    await fill(factory, 30)
    # 임베딩 지표 판정기가 있으면 Monitor는 임베딩 모델 이름이 필요하다
    recorded = await monitor(factory, ok, broken, embedding_model="m@r").evaluate(WIN)

    assert [r.binding.name for r in recorded] == ["fixed_threshold"]
    assert [r.detector_name for r in await rows(factory) if r.window_start == T0] == [
        "fixed_threshold"
    ]


async def test_recorded_window_is_not_judged_again_and_hook_runs_once(factory: Factory) -> None:
    seen: list[list[RecordedWindow]] = []

    async def hook(session: AsyncSession, recorded: Sequence[RecordedWindow]) -> None:
        assert session.in_transaction()
        seen.append(list(recorded))

    det = FakeDetector()
    mon = monitor(factory, det, on_recorded=hook)
    first = await mon.evaluate(WIN)
    second = await mon.evaluate(WIN)

    assert len(first) == 1 and second == []
    assert len(seen) == 1


async def test_tick_fills_due_windows_after_last_recorded(factory: Factory) -> None:
    det = FakeDetector()
    async with factory() as s, s.begin():
        await add_window(s, T0 - W)
    now = T0 + 3 * W + timedelta(seconds=30)  # 09:15:30 → 09:00·09:05·09:10 창
    recorded = await monitor(factory, det, now=lambda: now).tick()

    assert [r.window.start for r in recorded] == [T0, T0 + W, T0 + 2 * W]
    assert await monitor(factory, det, now=lambda: now).tick() == []


MODEL = "sentence-transformers/all-MiniLM-L6-v2@rev"
DIM = 384


def axis(i: int) -> list[float]:
    v = [0.0] * DIM
    v[i] = 1.0
    return v


async def test_embedding_distance_uses_same_model_embeddings_only(factory: Factory) -> None:
    """임베딩 거리 판정기: 같은 model_name 임베딩만 창 집계·baseline에 들어간다."""
    pair = ("embedding_distance", "embedding_distance")
    async with factory() as s, s.begin():
        for i in range(12):  # baseline 창 12개, 창마다 같은 방향 임베딩 3건(합계 36 ≥ 30)
            start = T0 - W * (i + 1)
            await add_window(s, start, metric=pair[1], detector=pair[0], mean_score=None)
            for j in range(3):
                pk = await add_scored_trace(s, start + timedelta(seconds=j), stage1=0.1)
                await add_embedding(s, pk, axis(0), model_name=MODEL)
        for j in range(30):  # 현재 창: 같은 모델은 직교 방향, 다른 모델은 baseline 방향
            pk = await add_scored_trace(s, T0 + timedelta(seconds=j), stage1=0.1)
            await add_embedding(s, pk, axis(1), model_name=MODEL)
            pk = await add_scored_trace(s, T0 + timedelta(seconds=j, milliseconds=500), stage1=0.1)
            await add_embedding(s, pk, axis(0), model_name="other-model")

    mon = DriftMonitor(
        factory,
        [DetectorBinding(EmbeddingDistanceDetector(), {"threshold": 0.5})],
        window_sec=300,
        settle_sec=30,
        embedding_model=MODEL,
    )
    recorded = await mon.evaluate(WIN)

    (row,) = recorded
    # 다른 모델 임베딩이 섞였다면 중심점이 45°가 되어 거리 ≈ 0.29
    assert row.verdict["deferred"] is False
    assert row.verdict["drift_score"] == pytest.approx(1.0)
    assert row.verdict["is_drift"] is True
    assert row.record.sample_count == 60


async def test_embedding_distance_defers_without_embeddings(factory: Factory) -> None:
    pair = ("embedding_distance", "embedding_distance")
    await baseline(factory, pair)
    await fill(factory, 40)  # 점수만 있고 임베딩 없음
    mon = DriftMonitor(
        factory,
        [DetectorBinding(EmbeddingDistanceDetector(), {"threshold": 0.5})],
        window_sec=300,
        settle_sec=30,
        embedding_model=MODEL,
    )
    (row,) = await mon.evaluate(WIN)
    assert row.verdict["deferred"] is True and row.verdict["drift_score"] is None
