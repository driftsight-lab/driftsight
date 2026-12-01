"""계측 오버헤드 측정 도구 — 백분위수·비교군 구성·집계 (telemetry.md > 8)."""

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from src.rag.main import create_app
from src.sdk.overhead import (
    CONDITIONS,
    aggregate,
    build_runtime,
    condition_order,
    make_tracing,
    percentile,
    send_requests,
    summarize,
)

PRICING = {
    "batch_discount": 0.5,
    "models": {"claude-haiku-4-5-20251001": {"input": 1, "output": 5, "cache_read": 0.1}},
}
DOCS = [{"doc_id": "d1", "text": "paris is the capital of france"}]


def test_percentile_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95
    assert percentile(values, 100) == 100
    assert percentile([7.0], 95) == 7.0
    with pytest.raises(ValueError):
        percentile([], 95)


def test_summarize_reports_p50_p95_mean() -> None:
    assert summarize([1.0, 2.0, 3.0, 4.0]) == {"p50_ms": 2.0, "p95_ms": 4.0, "mean_ms": 2.5}


def test_condition_order_rotates_each_repeat() -> None:
    orders = [condition_order(i) for i in range(3)]
    assert orders[0] == list(CONDITIONS)
    assert [o[0] for o in orders] == list(CONDITIONS)  # 반복마다 첫 비교군이 바뀐다


def test_aggregate_reports_p95_difference_against_off() -> None:
    runs = [
        {"condition": c, "p50_ms": p, "p95_ms": p + 1, "mean_ms": p, "errors": 0}
        for c, p in (("off", 10.0), ("on", 11.0), ("collector_down", 12.0))
        for _ in range(2)
    ]
    summary = aggregate(runs)
    assert summary["off"]["p95_ms_std"] == 0
    assert summary["on"]["p95_diff_vs_off_ms"] == 1.0
    assert summary["collector_down"]["p95_diff_vs_off_ms"] == 2.0


def test_off_condition_has_no_exporter() -> None:
    tracing = make_tracing("off", "http://unused")
    assert tracing.counter is None
    tracing.shutdown()


@pytest.mark.asyncio
async def test_on_condition_exports_request_spans() -> None:
    memory = InMemorySpanExporter()
    tracing = make_tracing("on", "http://unused", exporter_factory=lambda _: memory)
    app = create_app(build_runtime(tracing, DOCS, 0.0, PRICING, "claude-haiku-4-5-20251001"))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://rag") as client,
    ):
        latencies, errors = await send_requests(client, ["capital of france"], 3)
    tracing.shutdown()
    assert len(latencies) == 3 and errors == 0
    names = {s.name for s in memory.get_finished_spans()}
    assert "rag.request" in names
    assert tracing.counter is not None and tracing.counter.exported >= 3


@pytest.mark.asyncio
async def test_off_condition_still_answers() -> None:
    tracing = make_tracing("off", "http://unused")
    app = create_app(build_runtime(tracing, DOCS, 0.0, PRICING, "claude-haiku-4-5-20251001"))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://rag") as client,
    ):
        _, errors = await send_requests(client, ["capital of france"], 2)
    assert errors == 0
