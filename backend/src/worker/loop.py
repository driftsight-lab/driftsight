"""배치 수집·처리 루프 (ADR-006 — 준실시간 배치, N건 또는 T초 중 먼저).

실제 검사는 `JobHandler`가 맡는다. 루프는 큐에서 배치를 모으고, 처리 결과에 따라
작업 상태를 전이시키는 일만 한다.

- `process`: 트랜잭션 밖에서 입력을 읽고 추론한다(CPU 추론 중 DB 락을 잡지 않음)
- `save`: 결과 INSERT. 작업 `DONE` 전이와 같은 트랜잭션에서 실행된다
- 처리 중 예외는 배치 전체를 실패 1회로 처리한다(policies.md > 6.1 검사 작업)
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from src.interfaces.exceptions import DetectorInputError
from src.shared.db import utc_now
from src.worker.metrics import WorkerMetrics
from src.worker.queue import ClaimedJob, JobError, SaveResults

logger = logging.getLogger(__name__)


@dataclass
class ProcessedBatch:
    errors: Mapping[int, JobError] = field(default_factory=dict)  # job_id → 실패 사유
    save: SaveResults | None = None


class JobHandler(Protocol):
    async def process(self, jobs: Sequence[ClaimedJob]) -> ProcessedBatch: ...


class Queue(Protocol):
    async def claim(self, limit: int, now: datetime) -> list[ClaimedJob]: ...

    async def settle(
        self,
        jobs: Sequence[ClaimedJob],
        errors: dict[int, JobError],
        now: datetime,
        save: SaveResults | None = None,
    ) -> None: ...

    async def fail(self, jobs: Sequence[ClaimedJob], error: JobError, now: datetime) -> None: ...

    async def reclaim_stale(self, now: datetime, ttl: timedelta) -> int: ...

    async def pending_count(self) -> int: ...


def error_of(exc: BaseException) -> JobError:
    """예외를 작업 실패 사유로. 입력 검증 실패만 재시도하지 않는다."""
    return JobError(f"{type(exc).__name__}: {exc}"[:1000], not isinstance(exc, DetectorInputError))


class WorkerLoop:
    def __init__(
        self,
        queue: Queue,
        handler: JobHandler,
        *,
        batch_size: int,
        batch_wait_seconds: float,
        poll_interval_seconds: float,
        stale_lock_seconds: float,
        metrics: WorkerMetrics | None = None,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._queue = queue
        self._handler = handler
        self._batch_size = batch_size
        self._batch_wait = batch_wait_seconds
        self._poll = poll_interval_seconds
        self._stale_ttl = timedelta(seconds=stale_lock_seconds)
        self._metrics = metrics or WorkerMetrics.create()
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep

    async def collect(self) -> list[ClaimedJob]:
        """N건이 차거나, 첫 작업을 잡은 뒤 T초가 지나면 돌려준다. 작업이 없으면 빈 리스트."""
        jobs: list[ClaimedJob] = []
        deadline: float | None = None
        while True:
            jobs += await self._queue.claim(self._batch_size - len(jobs), self._clock())
            if jobs and deadline is None:
                deadline = self._monotonic() + self._batch_wait
            if len(jobs) >= self._batch_size or deadline is None:
                return jobs
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                return jobs
            await self._sleep(min(self._poll, remaining))

    async def handle(self, jobs: Sequence[ClaimedJob]) -> None:
        try:
            batch = await self._handler.process(jobs)
            await self._queue.settle(jobs, dict(batch.errors), self._clock(), batch.save)
        except Exception as exc:
            logger.exception("eval batch failed (%d jobs)", len(jobs))
            self._metrics.job_failed.add(len(jobs), {"reason": "inference"})
            await self._queue.fail(jobs, error_of(exc), self._clock())

    async def run_once(self) -> int:
        """stale lock을 회수한 뒤 한 배치를 처리하고, 처리한 작업 수를 돌려준다."""
        reclaimed = await self._queue.reclaim_stale(self._clock(), self._stale_ttl)
        if reclaimed:
            logger.warning("reclaimed %d stale eval jobs", reclaimed)
        self._metrics.queue_depth.set(await self._queue.pending_count())
        jobs = await self.collect()
        if jobs:
            await self.handle(jobs)
        return len(jobs)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                processed = await self.run_once()
            except Exception:
                # DB 일시 장애 등 — 루프는 멈추지 않고 다음 폴링에서 다시 시도한다
                logger.exception("worker loop iteration failed")
                processed = 0
            if not processed:
                await self._wait(stop)

    async def _wait(self, stop: asyncio.Event) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=self._poll)
