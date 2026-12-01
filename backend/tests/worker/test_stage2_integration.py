"""2단계 채점 저장 통합 테스트 — PostgreSQL 필요 (`pytest -m integration`).

test-plan.md > 8.2-5(1단계 없는 2단계 거부), policies.md > 6.2(채점 실패·지출 한도에도 1단계 유지).
"""

from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.interfaces.exceptions import LLMPermanentError
from src.interfaces.stubs import StubDetector
from src.shared.config import get_settings
from src.shared.db import create_engine, utc_now
from src.shared.models import EvalJob, Evaluation, Trace, Version
from src.worker.loop import WorkerLoop
from src.worker.main import load_judge_configs, register_judge_versions
from src.worker.queue import JobQueue
from src.worker.results import Stage2WithoutStage1Error, insert_evaluations, total_llm_spend_usd
from src.worker.router import ThresholdSampleRouter
from src.worker.routing import RoutingPolicy, RoutingStep
from src.worker.settings import WorkerSettings
from src.worker.stage1 import Stage1Handler
from src.worker.stage2 import Stage2Step, stage2_row
from tests.worker.factory import add_trace_job, reset, upgrade_head
from tests.worker.test_stage2 import FakeJudge, _result

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
REPO = Path(__file__).resolve().parents[3]


@pytest_asyncio.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    get_settings.cache_clear()
    upgrade_head()
    engine = create_engine(get_settings())
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session, session.begin():
        await reset(session)
    yield sessionmaker
    await engine.dispose()


async def _run(
    factory: async_sessionmaker[AsyncSession], judge: FakeJudge, budget: str = "200"
) -> list[tuple[int, str, str]]:
    """τ=0.5·r=0으로 1단계 점수 0.7 → 모두 2단계 대상."""
    step = Stage2Step(
        judge, judge_prompt_version_id=None, budget_usd=Decimal(budget), deadline_seconds=240
    )
    handler = Stage1Handler(
        factory,
        StubDetector(0.7),
        routing=RoutingStep(ThresholdSampleRouter(), RoutingPolicy(0.5, 0.0)),
        stage2=step,
    )
    loop = WorkerLoop(
        JobQueue(factory, "w1"),
        handler,
        batch_size=16,
        batch_wait_seconds=0,
        poll_interval_seconds=0.01,
        stale_lock_seconds=300,
    )
    await loop.run_once()
    async with factory() as s:
        rows = await s.execute(
            select(Evaluation.stage, Evaluation.evaluator_key, Evaluation.routed_reason).order_by(
                Evaluation.trace_pk, Evaluation.stage
            )
        )
        return [(r.stage, r.evaluator_key, r.routed_reason) for r in rows.all()]


async def _statuses(factory: async_sessionmaker[AsyncSession]) -> list[str]:
    async with factory() as s:
        return list((await s.execute(select(EvalJob.status).order_by(EvalJob.id))).scalars())


async def test_stage2_saved_after_stage1_with_cost(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_trace_job(factory)

    rows = await _run(factory, FakeJudge())

    assert rows == [
        (1, "stub-detector-none", "threshold"),
        (2, "judge-m-judge-v1", "threshold"),
    ]
    async with factory() as s:
        judged = (await s.execute(select(Evaluation).where(Evaluation.stage == 2))).scalar_one()
        spent = await total_llm_spend_usd(s)
    assert (judged.cost_usd, judged.input_tokens, judged.label) == (
        Decimal("0.001235"),
        10,
        "HALLUCINATED",
    )
    assert spent == Decimal("0.001235")  # 트레이스 생성 비용 0 + 채점 비용
    assert await _statuses(factory) == ["DONE"]


async def test_judge_failure_keeps_stage1_and_finishes_job(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_trace_job(factory)
    await add_trace_job(factory)
    first = await _first_trace_id(factory)

    rows = await _run(factory, FakeJudge({first: LLMPermanentError("400")}))

    assert [stage for stage, _, _ in rows] == [1, 1, 2]
    assert await _statuses(factory) == ["DONE", "DONE"]


async def test_budget_reached_pauses_stage2_only(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_trace_job(factory)
    judge = FakeJudge()

    rows = await _run(factory, judge, budget="0")

    assert judge.seen == []
    assert rows == [(1, "stub-detector-none", "threshold")]
    assert await _statuses(factory) == ["DONE"]


async def test_stage2_without_stage1_is_rejected(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    trace_pk, _ = await add_trace_job(factory)
    row = stage2_row(trace_pk, "judge-m-judge-v1", _result("t"), "sample", None)

    with pytest.raises(Stage2WithoutStage1Error):
        async with factory() as s, s.begin():
            await insert_evaluations(s, [row], utc_now())

    async with factory() as s:
        assert (await s.execute(select(Evaluation))).first() is None


async def _first_trace_id(factory: async_sessionmaker[AsyncSession]) -> str:
    async with factory() as s:
        return (await s.execute(select(Trace.trace_id).order_by(Trace.id).limit(1))).scalar_one()


async def test_judge_prompt_is_registered_as_version(
    factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CONFIGS_DIR", str(REPO / "configs"))
    snaps = load_judge_configs(WorkerSettings())  # type: ignore[call-arg]

    first = await register_judge_versions(factory, snaps, "worker")
    again = await register_judge_versions(factory, snaps, "worker")

    async with factory() as s:
        version = (await s.execute(select(Version).where(Version.id == first))).scalar_one()
    assert (version.kind, version.name, again) == ("judge_prompt", "judge-v1", first)
