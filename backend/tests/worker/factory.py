"""워커 통합 테스트용 DB 준비 — 마이그레이션 후 트레이스·검사 작업을 직접 넣는다."""

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from src.shared.db import utc_now
from src.shared.models import EvalJob, Trace
from src.shared.models.enums import EvalJobStatus, TraceStatus

BACKEND = Path(__file__).resolve().parents[2]


def upgrade_head() -> None:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")


async def reset(session: AsyncSession) -> None:
    await session.execute(text("TRUNCATE traces RESTART IDENTITY CASCADE"))


async def add_trace_job(
    factory: async_sessionmaker[AsyncSession],
    *,
    answer: str | None = "Paris is the capital of France.",
    contexts: list[dict[str, Any]] | None = None,
    available_at: datetime | None = None,
) -> tuple[int, int]:
    """트레이스와 대기 작업 1건을 만들고 (trace_pk, job_id)를 돌려준다."""
    now = utc_now()
    async with factory() as session, session.begin():
        trace = Trace(
            trace_id=uuid.uuid4().hex,
            service_name="rag",
            question="What is the capital of France?",
            answer=answer,
            contexts=contexts
            if contexts is not None
            else [{"doc_id": "d1", "text": "Paris is the capital of France.", "score": 0.9}],
            provider="anthropic",
            model_name="claude-haiku-4-5",
            input_tokens=10,
            output_tokens=5,
            cost_usd=Decimal("0"),
            latency_ms=100,
            status=TraceStatus.OK,
            started_at=now - timedelta(seconds=1),
            ended_at=now,
            created_at=now,
        )
        session.add(trace)
        await session.flush()
        job = EvalJob(
            trace_pk=trace.id,
            status=EvalJobStatus.PENDING,
            attempts=0,
            available_at=available_at or now,
            created_at=now,
        )
        session.add(job)
        await session.flush()
        return trace.id, job.id
