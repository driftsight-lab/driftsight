"""트레이스 조회 (PostgreSQL 필요) — api.md 3.2 필터·정렬·페이지 · 3.3 상세."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.console.errors import ApiError
from src.console.params import make_range
from src.console.traces import service
from src.console.traces.repository import TraceFilter
from src.shared.models import Span
from tests.console.dbutil import add_trace, add_version, fresh_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
WINDOW = make_range(T0, T0 + timedelta(hours=1))
TID = "a" * 32


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine: AsyncEngine = await fresh_engine()
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


async def _seed(s: AsyncSession) -> int:
    pv = await add_version(s, "prompt", "rag-qa-v1")
    await add_trace(
        s,
        started_at=T0,
        trace_id=TID,
        prompt_version_id=pv,
        cost="0.003",
        question="Who wrote 100% of the report?",
        answer="Alice wrote it in 2020.",
        stage1=("0.92", "HALLUCINATED"),
        stage2=("0.25", "HALLUCINATED", "0.01"),
    )
    await add_trace(
        s, started_at=T0 + timedelta(minutes=1), cost="0.001", stage1=("0.05", "SUPPORTED")
    )
    await add_trace(s, started_at=T0 + timedelta(minutes=2), cost="0.002")  # 검사 전
    return pv


async def _list(s: AsyncSession, **kwargs: object) -> dict[str, object]:
    opts = {"page": 0, "size": 20, "sort_field": "startedAt", "descending": True}
    filt = {k: v for k, v in kwargs.items() if k not in opts}
    opts.update({k: v for k, v in kwargs.items() if k in opts})
    return await service.list_traces(s, TraceFilter(WINDOW, **filt), **opts)  # type: ignore[arg-type]


async def test_list_defaults_and_preview(session: AsyncSession) -> None:
    await _seed(session)

    body = await _list(session)

    content = body["content"]
    assert body["totalElements"] == 3
    assert [c["routedReason"] for c in content] == ["none", "none", "threshold"]  # 최신순
    first = content[-1]
    assert first["traceId"] == TID
    assert first["stage1Score"] == 0.92
    assert first["stage2Score"] == 0.25
    assert first["label"] == "HALLUCINATED"
    assert first["versions"] == {"prompt": "rag-qa-v1", "model": None, "retrieval": None}
    assert content[0]["stage1Score"] is None and content[0]["versions"] is None


async def test_list_filters(session: AsyncSession) -> None:
    pv = await _seed(session)

    assert (await _list(session, min_score=0.5))["totalElements"] == 1
    assert (await _list(session, max_score=0.5))["totalElements"] == 1  # 검사 전 트레이스 제외
    assert (await _list(session, routed_reason="none"))["totalElements"] == 2
    assert (await _list(session, label="SUPPORTED"))["totalElements"] == 1
    assert (await _list(session, prompt_version_id=pv))["totalElements"] == 1
    assert (await _list(session, keyword="ALICE"))["totalElements"] == 1
    assert (await _list(session, keyword="100%"))["totalElements"] == 1
    assert (await _list(session, keyword="0%o"))["totalElements"] == 0  # %는 와일드카드가 아님


async def test_list_sort_and_paging(session: AsyncSession) -> None:
    await _seed(session)

    by_cost = await _list(session, sort_field="costUsd", descending=False)
    second_page = await _list(session, page=1, size=2)
    beyond = await _list(session, page=5, size=2)

    assert [c["costUsd"] for c in by_cost["content"]] == [0.001, 0.002, 0.003]
    assert len(second_page["content"]) == 1 and second_page["hasNext"] is False
    assert beyond["content"] == [] and beyond["totalElements"] == 3


async def test_detail(session: AsyncSession) -> None:
    await _seed(session)
    detail = await service.get_trace(session, TID)

    assert detail["question"].startswith("Who wrote")
    assert [e["stage"] for e in detail["evaluations"]] == [1, 2]
    assert detail["evaluations"][1]["reason"] == "grounded"
    assert detail["versions"]["prompt"]["name"] == "rag-qa-v1"  # type: ignore[index]
    assert detail["versions"]["model"] is None  # type: ignore[index]
    assert detail["truncated"] == {"question": False, "answer": False, "contexts": False}
    assert detail["usage"] == {"inputTokens": 10, "outputTokens": 20}


async def test_detail_spans_and_truncated(session: AsyncSession) -> None:
    from sqlalchemy import select

    from src.shared.models import Evaluation, Trace

    await _seed(session)
    trace = (await session.execute(select(Trace).where(Trace.trace_id == TID))).scalar_one()
    trace.contexts = [{"doc_id": "d1", "text": "Alice wrote the report."}]
    stage1 = (
        await session.execute(
            select(Evaluation).where(Evaluation.trace_pk == trace.id, Evaluation.stage == 1)
        )
    ).scalar_one()
    stage1.hallucination_spans = [{"start": 15, "end": 22, "text": "in 2020"}]
    session.add(
        Span(
            trace_pk=trace.id,
            span_id="b" * 16,
            name="rag.request",
            kind="OTHER",
            attributes={"app.content.answer_truncated": True},
            started_at=T0,
            ended_at=T0 + timedelta(milliseconds=250),
            created_at=T0,
        )
    )
    await session.flush()

    detail = await service.get_trace(session, TID)

    assert detail["contexts"] == [{"docId": "d1", "score": None, "text": "Alice wrote the report."}]
    spans = detail["evaluations"][0]["spans"]
    assert spans == [{"start": 15, "end": 22, "text": "in 2020"}]
    assert detail["answer"][15:22] == "in 2020"  # 오프셋은 저장된 answer 기준
    assert detail["spans"][0]["durationMs"] == 250.0
    assert detail["truncated"]["answer"] is True


async def test_detail_not_found(session: AsyncSession) -> None:
    with pytest.raises(ApiError) as exc:
        await service.get_trace(session, "f" * 32)
    assert exc.value.code == "TRACE_NOT_FOUND"
