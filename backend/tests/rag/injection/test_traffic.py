"""트래픽 생성기 — 재현성(8.5-15)·간격·실패 격리, 주입 회차 스팬 속성."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from src.rag.injection.traffic import (
    load_questions,
    planned_times,
    question_order,
    request_count,
    run_traffic,
)
from src.rag.main import answer_question
from tests.rag.injection.helpers import fake_runtime

QUESTIONS = [f"q{i}" for i in range(10)]


def test_same_seed_same_order_and_different_seed_differs() -> None:
    a = question_order(QUESTIONS, 42, 25)
    assert a == question_order(QUESTIONS, 42, 25)
    assert a != question_order(QUESTIONS, 43, 25)
    assert len(a) == 25
    assert sorted(a[:10]) == sorted(QUESTIONS)  # 한 바퀴 안에서는 중복 없이


def test_request_count_and_planned_times() -> None:
    assert request_count(0.5, 90) == 2700
    start = datetime(2026, 12, 1, tzinfo=UTC)
    assert planned_times(start, [20, 30], immediate=False) == [
        start + timedelta(minutes=20),
        start + timedelta(minutes=30),
    ]
    assert planned_times(start, [20, 30], immediate=True) == [start, start]


def test_load_questions_reads_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "q.jsonl"
    rows = [{"question": "a"}, {"question": " "}, {"question": "b"}]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n\n", encoding="utf-8")

    assert load_questions(path) == ["a", "b"]
    (tmp_path / "empty.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        load_questions(tmp_path / "empty.jsonl")


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 6))
        await asyncio.sleep(0)  # 앞서 띄운 요청 태스크가 실행되게 양보한다
        self.now += seconds


@pytest.mark.asyncio
async def test_requests_are_spaced_by_rps_and_failures_counted() -> None:
    clock = FakeClock()
    sent: list[tuple[float, str]] = []

    async def ask(q: str) -> None:
        sent.append((clock.now, q))
        if q == "q1":
            raise RuntimeError("boom")

    stats = await run_traffic(
        ask, ["q0", "q1", "q2"], 0.5, stop=asyncio.Event(), clock=clock, sleep=clock.sleep
    )

    assert [t for t, _ in sent] == [0.0, 2.0, 4.0]
    assert stats.sent == 3 and stats.failed == 1


@pytest.mark.asyncio
async def test_stop_prevents_remaining_requests() -> None:
    clock = FakeClock()
    stop = asyncio.Event()
    sent: list[str] = []

    async def ask(q: str) -> None:
        sent.append(q)
        stop.set()

    stats = await run_traffic(ask, QUESTIONS, 1.0, stop=stop, clock=clock, sleep=clock.sleep)

    assert sent == ["q0"] and stats.sent == 1


@pytest.mark.asyncio
async def test_injection_requests_carry_run_id() -> None:
    memory = InMemorySpanExporter()
    rt = fake_runtime(None, memory=memory)

    outcome = await answer_question(rt, "capital of france", injection_run_id="r-1")
    await answer_question(rt, "capital of france")

    assert outcome.status == 200 and outcome.error_code is None
    roots = [s for s in memory.get_finished_spans() if s.name == "rag.request"]
    assert roots[0].attributes is not None and roots[0].attributes["app.injection.run_id"] == "r-1"
    assert roots[1].attributes is not None and "app.injection.run_id" not in roots[1].attributes
