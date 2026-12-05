"""콘솔 통합 테스트 공용 — 마이그레이션 head 적용 후 빈 테이블로 시작한다."""

from pathlib import Path

import httpx
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from src.shared.config import get_settings
from src.shared.db import create_engine

BACKEND = Path(__file__).resolve().parents[2]

# 콘솔이 읽는 테이블 전부 — FK 순서와 무관하게 CASCADE로 비운다
TABLES = (
    "sessions, users, evaluations, embeddings, eval_jobs, spans, quality_windows, "
    "version_changes, traces, versions"
)


async def fresh_engine() -> AsyncEngine:
    get_settings.cache_clear()
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")
    engine = create_engine(get_settings())
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    return engine


SECRET = "test-secret-key-" + "x" * 16  # 32자 — 테스트 전용 더미 키
USERNAME = "admin"
PASSWORD = "admin-password-01"  # 테스트 전용 더미 비밀번호


async def seed_admin(engine: AsyncEngine) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.console.auth.accounts import upsert_account
    from src.shared.db import utc_now

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s, s.begin():
        await upsert_account(
            s, username=USERNAME, password=PASSWORD, display_name="운영자", now=utc_now()
        )


def console_client(engine: AsyncEngine, **service_kwargs: object) -> httpx.AsyncClient:
    """세션 쿠키가 `Secure`이므로 https 기준 URL로 만든다."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from src.console.auth.service import AuthService
    from src.console.main import create_app
    from src.console.settings import SESSION_TTL

    kwargs: dict[str, object] = {"secret_key": SECRET, "ttl": SESSION_TTL, **service_kwargs}
    app = create_app(
        async_sessionmaker(engine, expire_on_commit=False),
        AuthService(**kwargs),  # type: ignore[arg-type]
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="https://console")


async def login(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/login", json={"username": USERNAME, "password": PASSWORD}
    )


# 평가자 식별자 — `{모델명}-{서빙형식}`(api.md 3.3)
STAGE1_EVALUATOR = "lettucedetect-onnx-fp32"
STAGE2_EVALUATOR = "claude-sonnet-5-5"


async def add_version(session: object, kind: str, name: str) -> int:
    """`versions` 1건. 해시는 이름에서 만든다."""
    import hashlib

    from src.shared.db import utc_now
    from src.shared.models import Version

    v = Version(
        kind=kind,
        name=name,
        content_hash=hashlib.sha256(f"{kind}:{name}".encode()).hexdigest(),
        config={"name": name},
        created_at=utc_now(),
    )
    session.add(v)  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    return int(v.id)


async def add_trace(
    session: object,
    *,
    started_at: object,
    cost: str = "0.001",
    latency_ms: int = 100,
    prompt_version_id: int | None = None,
    stage1: tuple[str, str] | None = None,
    stage2: tuple[str, str | None, str] | None = None,
    trace_id: str | None = None,
    question: str = "What is drift?",
    answer: str | None = "Drift is change.",
) -> int:
    """트레이스 1건과 선택적 1·2단계 평가. stage1=(점수, 라벨), stage2=(점수, 라벨, 비용)."""
    import uuid
    from datetime import timedelta
    from decimal import Decimal

    from src.shared.models import Evaluation, Trace

    start = started_at
    trace = Trace(
        trace_id=trace_id or uuid.uuid4().hex,
        service_name="rag",
        question=question,
        answer=answer,
        provider="anthropic",
        model_name="claude-haiku-4-5",
        input_tokens=10,
        output_tokens=20,
        cost_usd=Decimal(cost),
        latency_ms=latency_ms,
        prompt_version_id=prompt_version_id,
        status="OK" if answer is not None else "ERROR",
        started_at=start,
        ended_at=start + timedelta(milliseconds=latency_ms),  # type: ignore[operator]
        created_at=start + timedelta(seconds=1),  # type: ignore[operator]
    )
    session.add(trace)  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    now = start + timedelta(seconds=2)  # type: ignore[operator]
    if stage1 is not None:
        session.add(  # type: ignore[attr-defined]
            Evaluation(
                trace_pk=trace.id,
                stage=1,
                evaluator_key=STAGE1_EVALUATOR,
                score=Decimal(stage1[0]),
                label=stage1[1],
                routed_reason="threshold" if stage2 else "none",
                cost_usd=Decimal(0),
                latency_ms=5,
                created_at=now,
            )
        )
    if stage2 is not None:
        session.add(  # type: ignore[attr-defined]
            Evaluation(
                trace_pk=trace.id,
                stage=2,
                evaluator_key=STAGE2_EVALUATOR,
                score=Decimal(stage2[0]),
                label=stage2[1],
                routed_reason="threshold",
                reason_text="grounded",
                cost_usd=Decimal(stage2[2]),
                latency_ms=900,
                created_at=now + timedelta(seconds=1),
            )
        )
    await session.flush()  # type: ignore[attr-defined]
    return int(trace.id)
