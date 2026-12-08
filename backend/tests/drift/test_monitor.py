"""판정 결과 정규화와 기록 행 변환 — DB 없이."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from src.drift.detectors import DetectorBinding
from src.drift.embedding_distance import EmbeddingDistanceDetector
from src.drift.investigation import InvestigationStep
from src.drift.main import schedule
from src.drift.monitor import DriftMonitor, normalize, to_record
from src.drift.settings import DriftSettings
from src.drift.window import Window
from src.interfaces.types import WindowStats
from tests.drift.fakes import FakeDetector

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
WIN = Window(T0, T0 + timedelta(minutes=5))


def stats(scores: list[float], rate: float) -> WindowStats:
    return WindowStats(
        window_start=WIN.start.isoformat(),
        window_end=WIN.end.isoformat(),
        sample_count=len(scores),
        scores=scores,
        hallucination_rate=rate,
    )


def test_normalize_deferred_clears_drift() -> None:
    got = normalize({"is_drift": True, "drift_score": 0.4, "deferred": True, "detail": "x"})
    assert got == {"is_drift": False, "drift_score": None, "deferred": True, "detail": "x"}


def test_normalize_missing_score_is_deferred() -> None:
    got = normalize({"is_drift": True, "drift_score": None, "deferred": False, "detail": ""})
    assert got["deferred"] and not got["is_drift"]


def test_normalize_keeps_valid_verdict() -> None:
    verdict = {"is_drift": True, "drift_score": 0.4, "deferred": False, "detail": ""}
    assert normalize(verdict) == verdict  # type: ignore[arg-type]


def test_quality_row_fills_mean_only() -> None:
    binding = DetectorBinding(FakeDetector(), {"threshold": 0.3})
    verdict = {"is_drift": True, "drift_score": 0.1234567, "deferred": False, "detail": ""}
    rec = to_record(binding, WIN, stats([0.9, 0.6], 0.5), verdict, T0)  # type: ignore[arg-type]
    assert rec.mean_score == Decimal("0.75")
    assert rec.hallucination_rate is None
    assert rec.drift_score == Decimal("0.123457")
    assert rec.detector_config == {"threshold": 0.3}
    assert (rec.window_size_sec, rec.sample_count, rec.is_drift) == (300, 2, True)


def test_rate_row_fills_rate_only() -> None:
    binding = DetectorBinding(FakeDetector(metric="hallucination_rate"))
    verdict = normalize({"is_drift": False, "drift_score": None, "deferred": True, "detail": ""})
    rec = to_record(binding, WIN, stats([0.9, 0.6, 0.1], 1 / 3), verdict, T0)
    assert rec.mean_score is None
    assert rec.hallucination_rate == Decimal("0.3333")
    assert rec.drift_score is None and rec.detector_config is None


def test_empty_window_has_no_aggregate() -> None:
    binding = DetectorBinding(FakeDetector())
    verdict = normalize({"is_drift": False, "drift_score": None, "deferred": True, "detail": ""})
    rec = to_record(binding, WIN, stats([], 0.0), verdict, T0)
    assert rec.sample_count == 0 and rec.mean_score is None


def test_monitor_requires_bindings() -> None:
    with pytest.raises(ValueError):
        DriftMonitor(None, [], window_sec=300, settle_sec=30)  # type: ignore[arg-type]


def test_schedule_aligns_to_window_boundary() -> None:
    settings = DriftSettings(database_url="postgresql+asyncpg://u:p@h/db")  # type: ignore[arg-type]
    monitor = DriftMonitor(
        None,  # type: ignore[arg-type]
        [DetectorBinding(FakeDetector())],
        window_sec=300,
        settle_sec=30,
    )
    scheduler = AsyncIOScheduler(timezone="UTC")
    investigation = InvestigationStep(None, None, None)  # type: ignore[arg-type]
    schedule(scheduler, monitor, investigation, settings)
    job, sweep = scheduler.get_jobs()
    assert isinstance(sweep.trigger, IntervalTrigger)
    assert sweep.trigger.interval == timedelta(seconds=60) and sweep.max_instances == 1
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval == timedelta(seconds=300)
    start = job.trigger.start_date
    assert (start.minute % 5, start.second) == (0, 30)
    assert job.max_instances == 1 and job.coalesce


def test_embedding_binding_requires_embedding_model() -> None:
    binding = DetectorBinding(EmbeddingDistanceDetector(), {"threshold": 0.1})
    with pytest.raises(ValueError, match="embedding model"):
        DriftMonitor(None, [binding], window_sec=300, settle_sec=30)  # type: ignore[arg-type]
    DriftMonitor(None, [binding], window_sec=300, settle_sec=30, embedding_model="m@r")  # type: ignore[arg-type]
