"""대시보드 집계 (PostgreSQL 필요) — api.md 2.2~2.4."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.console.metrics import service
from src.console.params import make_range
from src.shared.models import QualityWindow, VersionChange
from tests.console.dbutil import add_trace, add_version, fresh_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
RANGE = make_range(T0, T0 + timedelta(hours=2))


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine: AsyncEngine = await fresh_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


async def _seed(s: AsyncSession) -> tuple[int, int]:
    v1 = await add_version(s, "prompt", "rag-qa-v1")
    v2 = await add_version(s, "prompt", "rag-qa-v2")
    # v1: 정상 2건(1단계만), v2: 환각 의심 1건(2단계 판정 정상) + 미검사 1건
    await add_trace(s, started_at=T0, prompt_version_id=v1, stage1=("0.1", "SUPPORTED"))
    await add_trace(
        s, started_at=T0 + timedelta(minutes=5), prompt_version_id=v1, stage1=("0.3", "SUPPORTED")
    )
    await add_trace(
        s,
        started_at=T0 + timedelta(minutes=70),
        prompt_version_id=v2,
        latency_ms=900,
        stage1=("0.9", "HALLUCINATED"),
        stage2=("0.4", "HALLUCINATED", "0.02"),
    )
    await add_trace(s, started_at=T0 + timedelta(minutes=75), prompt_version_id=v2)
    # 기간 밖
    await add_trace(s, started_at=T0 - timedelta(minutes=1), stage1=("1", "HALLUCINATED"))
    return v1, v2


async def test_summary(session: AsyncSession) -> None:
    await _seed(session)

    body = await service.get_summary(session, RANGE, None)

    assert body["traceCount"] == 4
    # (0.9 + 0.7 + 0.4) / 3
    assert body["avgQualityScore"] == pytest.approx(0.6667, abs=1e-4)
    assert body["hallucinationRate"] == pytest.approx(0.3333, abs=1e-4)
    assert body["stage2Ratio"] == pytest.approx(0.3333, abs=1e-4)
    assert body["generationCostUsd"] == 0.004
    assert body["evaluationCostUsd"] == 0.02
    assert body["totalCostUsd"] == 0.024
    assert body["p95LatencyMs"] > 100


async def test_summary_filters_prompt_version(session: AsyncSession) -> None:
    v1, _ = await _seed(session)

    body = await service.get_summary(session, RANGE, v1)

    assert body["traceCount"] == 2
    assert body["hallucinationRate"] == 0.0
    assert body["stage2Ratio"] == 0.0


async def test_summary_empty_range(session: AsyncSession) -> None:
    body = await service.get_summary(session, make_range(T0, T0), None)

    assert body["traceCount"] == 0
    assert body["avgQualityScore"] is None


async def test_cost_by_version_and_hour(session: AsyncSession) -> None:
    await _seed(session)

    by_version = await service.get_cost(session, RANGE, "version")
    by_hour = await service.get_cost(session, RANGE, "hour")

    assert [(i["label"], i["traceCount"], i["stage2Count"]) for i in by_version["items"]] == [
        ("rag-qa-v1", 2, 0),
        ("rag-qa-v2", 2, 1),
    ]
    assert [i["key"] for i in by_hour["items"]] == ["2026-12-01T09:00:00Z", "2026-12-01T10:00:00Z"]
    # 1건 0.02 × 1단계 3건 = 0.06, 실제 0.02 → 절감 0.6667
    assert by_version["projectedFullJudgeCostUsd"] == 0.06
    assert by_version["savingRate"] == pytest.approx(0.6667, abs=1e-4)


async def test_timeseries_points_and_annotations(session: AsyncSession) -> None:
    v1, v2 = await _seed(session)
    for i, (n, drift) in enumerate([(12, None), (40, Decimal("0.1"))]):
        start = T0 + timedelta(minutes=5 * i)
        for detector in ("fixed_threshold", "ks_test"):
            session.add(
                QualityWindow(
                    metric="quality_score",
                    window_start=start,
                    window_end=start + timedelta(minutes=5),
                    window_size_sec=300,
                    sample_count=n,
                    mean_score=Decimal("0.8"),
                    drift_score=drift,
                    detector_name=detector,
                    is_drift=False,
                    computed_at=start + timedelta(minutes=6),
                )
            )
    session.add(
        VersionChange(
            kind="prompt",
            from_version_id=v1,
            to_version_id=v2,
            source="injection",
            changed_at=T0 + timedelta(minutes=60),
        )
    )
    await session.flush()

    body = await service.get_timeseries(
        session, RANGE, metric="quality_score", detector_name="fixed_threshold", window_size_sec=300
    )

    assert [(p["sampleCount"], p["deferred"]) for p in body["points"]] == [(12, True), (40, False)]
    assert body["annotations"][0]["label"] == "prompt: rag-qa-v1 → rag-qa-v2"
    assert body["annotations"][0]["source"] == "injection"
