"""Drift Monitor 통합 테스트용 데이터 — 점수가 붙은 트레이스·집계 창·인시던트를 직접 넣는다."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import Embedding, Evaluation, Incident, QualityWindow, Trace
from src.shared.models.enums import (
    EvalLabel,
    IncidentStatus,
    QualityMetric,
    RoutedReason,
    TraceStatus,
)
from tests.worker.factory import upgrade_head

Factory = async_sessionmaker[AsyncSession]


@pytest_asyncio.fixture
async def factory() -> AsyncIterator[Factory]:
    get_settings.cache_clear()
    upgrade_head()
    engine = create_engine(get_settings())
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "TRUNCATE notifications, agent_steps, incidents, quality_windows, traces "
                "RESTART IDENTITY CASCADE"
            )
        )
        # 콘솔 알림 설정(kind=notification)이 남아 있으면 알림 발송 여부·쿨다운이 바뀐다
        await session.execute(text("DELETE FROM version_changes WHERE kind = 'notification'"))
        await session.execute(text("DELETE FROM versions WHERE kind = 'notification'"))
    yield sessionmaker
    await engine.dispose()


async def add_scored_trace(
    session: AsyncSession,
    started_at: datetime,
    *,
    stage1: float | None,
    stage2: float | None = None,
    label1: str = EvalLabel.SUPPORTED.value,
    label2: str | None = None,
    evaluated_at: datetime | None = None,
) -> int:
    """트레이스 1건과 단계별 평가를 넣는다. `stage1=None`이면 검사 전 트레이스."""
    trace = Trace(
        trace_id=uuid.uuid4().hex,
        service_name="rag",
        question="q",
        answer="a",
        contexts=[],
        provider="anthropic",
        model_name="claude-haiku-4-5",
        input_tokens=1,
        output_tokens=1,
        cost_usd=Decimal("0"),
        latency_ms=10,
        status=TraceStatus.OK,
        started_at=started_at,
        ended_at=started_at + timedelta(milliseconds=10),
        created_at=started_at + timedelta(milliseconds=20),
    )
    session.add(trace)
    await session.flush()
    at = evaluated_at or started_at + timedelta(seconds=1)
    if stage1 is not None:
        session.add(_evaluation(trace.id, 1, stage1, label1, at))
    if stage2 is not None:
        session.add(_evaluation(trace.id, 2, stage2, label2 or EvalLabel.SUPPORTED.value, at))
    await session.flush()
    return trace.id


def _evaluation(trace_pk: int, stage: int, score: float, label: str, at: datetime) -> Evaluation:
    return Evaluation(
        trace_pk=trace_pk,
        stage=stage,
        evaluator_key=f"test-stage{stage}",
        score=Decimal(str(score)),
        label=label,
        hallucination_spans=None,
        routed_reason=RoutedReason.NONE.value,
        reason_text=None,
        judge_prompt_version_id=None,
        input_tokens=None,
        output_tokens=None,
        cost_usd=Decimal("0"),
        latency_ms=1,
        created_at=at,
    )


async def add_window(
    session: AsyncSession,
    start: datetime,
    *,
    size_sec: int = 300,
    metric: str = QualityMetric.QUALITY_SCORE.value,
    detector: str = "fixed_threshold",
    is_drift: bool = False,
    drift_score: float | None = 0.01,
    mean_score: float | None = 0.9,
    sample_count: int = 40,
) -> int:
    window = QualityWindow(
        metric=metric,
        window_start=start,
        window_end=start + timedelta(seconds=size_sec),
        window_size_sec=size_sec,
        sample_count=sample_count,
        mean_score=None if mean_score is None else Decimal(str(mean_score)),
        hallucination_rate=None,
        drift_score=None if drift_score is None else Decimal(str(drift_score)),
        detector_name=detector,
        detector_config=None,
        is_drift=is_drift,
        computed_at=start + timedelta(seconds=size_sec + 30),
    )
    session.add(window)
    await session.flush()
    return window.id


async def add_incident(
    session: AsyncSession,
    trigger_window_id: int,
    detected_at: datetime,
    *,
    status: str = IncidentStatus.OPEN.value,
    resolved_at: datetime | None = None,
    metric: str = QualityMetric.QUALITY_SCORE.value,
    detector: str = "fixed_threshold",
) -> uuid.UUID:
    incident = Incident(
        id=uuid.uuid4(),
        metric=metric,
        detector_name=detector,
        trigger_window_id=trigger_window_id,
        detected_at=detected_at,
        estimated_start_at=None,
        status=status,
        agent_result=None,
        agent_fallback=False,
        top1_version_change_id=None,
        resolved_at=resolved_at,
        created_at=detected_at,
        updated_at=None,
    )
    session.add(incident)
    await session.flush()
    return incident.id


async def add_embedding(
    session: AsyncSession, trace_pk: int, vector: list[float], *, model_name: str
) -> None:
    """트레이스 1건의 응답 임베딩(erd.md > embeddings, 1:1)."""
    session.add(
        Embedding(trace_pk=trace_pk, vector=vector, model_name=model_name, created_at=utc_now())
    )
    await session.flush()
