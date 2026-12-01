"""배치 수집·처리 루프 — ADR-006 (N건 또는 T초), policies.md > 6.1 검사 작업 재시도."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from src.interfaces.exceptions import DetectorInputError
from src.worker.loop import ProcessedBatch, WorkerLoop
from src.worker.queue import ClaimedJob, JobError, SaveResults

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _job(i: int) -> ClaimedJob:
    return ClaimedJob(id=i, trace_pk=i, attempts=1, locked_at=NOW)


class FakeQueue:
    def __init__(self, arrivals: list[int]) -> None:
        self.arrivals = arrivals  # claim 호출마다 새로 들어오는 작업 수
        self.next_id = 1
        self.limits: list[int] = []
        self.settled: list[tuple[list[int], dict[int, JobError], bool]] = []
        self.failed: list[tuple[list[int], JobError]] = []
        self.reclaims: list[timedelta] = []

    async def claim(self, limit: int, now: datetime) -> list[ClaimedJob]:
        self.limits.append(limit)
        n = min(self.arrivals.pop(0) if self.arrivals else 0, limit)
        jobs = [_job(self.next_id + k) for k in range(n)]
        self.next_id += n
        return jobs

    async def settle(
        self,
        jobs: Sequence[ClaimedJob],
        errors: dict[int, JobError],
        now: datetime,
        save: SaveResults | None = None,
    ) -> None:
        self.settled.append(([j.id for j in jobs], errors, save is not None))

    async def fail(self, jobs: Sequence[ClaimedJob], error: JobError, now: datetime) -> None:
        self.failed.append(([j.id for j in jobs], error))

    async def reclaim_stale(self, now: datetime, ttl: timedelta) -> int:
        self.reclaims.append(ttl)
        return 0

    async def pending_count(self) -> int:
        return len(self.arrivals)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class Handler:
    def __init__(self, batch: ProcessedBatch | Exception) -> None:
        self.batch = batch
        self.seen: list[list[int]] = []

    async def process(self, jobs: Sequence[ClaimedJob]) -> ProcessedBatch:
        self.seen.append([j.id for j in jobs])
        if isinstance(self.batch, Exception):
            raise self.batch
        return self.batch


def _loop(queue: FakeQueue, handler: Handler, clock: FakeClock, size: int = 16) -> WorkerLoop:
    return WorkerLoop(
        queue,
        handler,
        batch_size=size,
        batch_wait_seconds=2,
        poll_interval_seconds=0.5,
        stale_lock_seconds=300,
        clock=lambda: NOW,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )


async def test_returns_immediately_when_batch_is_full() -> None:
    queue, clock = FakeQueue([16]), FakeClock()

    jobs = await _loop(queue, Handler(ProcessedBatch()), clock).collect()

    assert len(jobs) == 16
    assert clock.sleeps == []


async def test_waits_up_to_t_seconds_after_first_job() -> None:
    queue, clock = FakeQueue([1, 0, 2, 0, 0, 0]), FakeClock()

    jobs = await _loop(queue, Handler(ProcessedBatch()), clock).collect()

    assert [j.id for j in jobs] == [1, 2, 3]
    assert sum(clock.sleeps) == pytest.approx(2.0)
    assert queue.limits[:3] == [16, 15, 15]


async def test_stops_waiting_when_batch_fills() -> None:
    queue, clock = FakeQueue([10, 10]), FakeClock()

    jobs = await _loop(queue, Handler(ProcessedBatch()), clock).collect()

    assert len(jobs) == 16
    assert queue.limits == [16, 6]


async def test_empty_queue_returns_without_waiting() -> None:
    queue, clock = FakeQueue([0]), FakeClock()

    assert await _loop(queue, Handler(ProcessedBatch()), clock).collect() == []
    assert clock.sleeps == []


async def test_settles_with_handler_errors_and_save() -> None:
    async def save(session: object) -> None: ...

    errors = {2: JobError("bad")}
    queue, handler = FakeQueue([3]), Handler(ProcessedBatch(errors=errors, save=save))  # type: ignore[arg-type]

    assert await _loop(queue, handler, FakeClock(), size=3).run_once() == 3
    assert queue.settled == [([1, 2, 3], errors, True)]
    assert queue.failed == []


async def test_handler_exception_fails_whole_batch_retryable() -> None:
    queue = FakeQueue([2])

    await _loop(queue, Handler(RuntimeError("onnx crashed")), FakeClock(), size=2).run_once()

    [(ids, error)] = queue.failed
    assert ids == [1, 2]
    assert error.retryable and "onnx crashed" in error.message


async def test_input_error_is_not_retried() -> None:
    queue = FakeQueue([1])

    await _loop(queue, Handler(DetectorInputError("empty answer")), FakeClock(), 1).run_once()

    assert queue.failed[0][1].retryable is False


async def test_reclaims_stale_locks_before_each_batch() -> None:
    queue = FakeQueue([0])

    await _loop(queue, Handler(ProcessedBatch()), FakeClock()).run_once()

    assert queue.reclaims == [timedelta(minutes=5)]


async def test_records_queue_depth_and_failed_jobs() -> None:
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    from src.worker.metrics import WorkerMetrics

    reader = InMemoryMetricReader()
    metrics = WorkerMetrics.create(MeterProvider(metric_readers=[reader]).get_meter("t"))
    queue = FakeQueue([2, 0, 0])  # FakeQueue는 남은 arrivals 수를 대기 작업 수로 돌려준다
    loop = WorkerLoop(
        queue,
        Handler(RuntimeError("boom")),
        batch_size=2,
        batch_wait_seconds=2,
        poll_interval_seconds=0.5,
        stale_lock_seconds=300,
        metrics=metrics,
        clock=lambda: NOW,
    )

    await loop.run_once()

    data = reader.get_metrics_data()
    points = {
        m.name: list(m.data.data_points)
        for rm in data.resource_metrics
        for sm in rm.scope_metrics
        for m in sm.metrics
    }
    assert points["app.eval.queue.depth"][0].value == 3
    assert points["app.eval.job.failed"][0].value == 2
