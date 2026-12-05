"""검사 작업 큐 repository — `eval_jobs` 점유·완료·실패 (ADR-004, erd.md > 5.3).

- 점유는 `FOR UPDATE SKIP LOCKED`로만 한다(erd.md > 7. 정합성 규칙 2). 점유 시 `attempts` +1
- 실패는 백오프 후 재대기, 재시도 3회를 다 쓰면 `FAILED` (policies.md > 4 · 6.1)
- 완료·실패 전이는 점유 시각(`locked_at`)이 그대로인 행에만 적용한다. 회수된 뒤 늦게 끝난
  워커가 다른 워커의 점유를 덮어쓰지 않게 하기 위해서다.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Update, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.shared.models import EvalJob
from src.shared.models.enums import EvalJobStatus

# policies.md > 6.1 — 검사 작업 재시도 3회, 백오프 2s → 8s → 32s
RETRY_BACKOFF_SECONDS: tuple[int, ...] = (2, 8, 32)
MAX_RETRIES = len(RETRY_BACKOFF_SECONDS)
STALE_LOCK_ERROR = "stale lock reclaimed"


@dataclass(frozen=True)
class ClaimedJob:
    id: int
    trace_pk: int
    attempts: int  # 이번 점유를 포함한 점유 횟수
    locked_at: datetime


@dataclass(frozen=True)
class JobError:
    message: str
    retryable: bool = True  # False면 입력 검증 실패 — 즉시 FAILED (policies.md > 6.1)


def retry_delay(attempts: int, *, retryable: bool = True) -> timedelta | None:
    """실패한 작업의 재대기 간격. None이면 `FAILED`.

    `attempts`는 점유 횟수라 첫 실패가 1이다. 첫 시도 + 재시도 3회까지 허용한다.
    """
    if not retryable or attempts > MAX_RETRIES:
        return None
    return timedelta(seconds=RETRY_BACKOFF_SECONDS[max(attempts, 1) - 1])


SaveResults = Callable[[AsyncSession], Awaitable[None]]


class JobQueue:
    """`eval_jobs` 상태 전이. 메서드 하나가 트랜잭션 하나다."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], worker_id: str) -> None:
        self._sessionmaker = sessionmaker
        self.worker_id = worker_id

    async def claim(self, limit: int, now: datetime) -> list[ClaimedJob]:
        """대기 작업을 최대 `limit`건 점유한다. 다른 워커가 잡은 행은 건너뛴다."""
        if limit <= 0:
            return []
        candidates = (
            select(EvalJob.id)
            .where(EvalJob.status == EvalJobStatus.PENDING, EvalJob.available_at <= now)
            .order_by(EvalJob.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        stmt = (
            update(EvalJob)
            .where(EvalJob.id.in_(candidates.scalar_subquery()))
            .values(
                status=EvalJobStatus.RUNNING,
                locked_at=now,
                locked_by=self.worker_id,
                attempts=EvalJob.attempts + 1,
                updated_at=now,
            )
            .returning(EvalJob.id, EvalJob.trace_pk, EvalJob.attempts)
        )
        async with self._sessionmaker() as session, session.begin():
            rows = (await session.execute(stmt)).all()
        jobs = [ClaimedJob(r.id, r.trace_pk, r.attempts, now) for r in rows]
        return sorted(jobs, key=lambda j: j.id)

    async def settle(
        self,
        jobs: Sequence[ClaimedJob],
        errors: dict[int, JobError],
        now: datetime,
        save: SaveResults | None = None,
    ) -> None:
        """결과 저장과 작업 상태 전이를 한 트랜잭션으로 묶는다.

        `errors`에 없는 작업은 `DONE`, 있는 작업은 재대기 또는 `FAILED`.
        `save`가 실패하면 전체를 되돌리고 예외를 올린다(호출자가 전부 실패로 처리).
        """
        async with self._sessionmaker() as session, session.begin():
            if save is not None:
                await save(session)
            for job in jobs:
                error = errors.get(job.id)
                if error is None:
                    await self._transition(session, job, now, status=EvalJobStatus.DONE)
                else:
                    await _fail(session, job, error, now)

    async def pending_count(self) -> int:
        """`app.eval.queue.depth` — 대기 중인 작업 수(백오프 대기 포함)."""
        stmt = select(func.count()).where(EvalJob.status == EvalJobStatus.PENDING)
        async with self._sessionmaker() as session:
            return int((await session.execute(stmt)).scalar_one())

    async def reclaim_stale(self, now: datetime, ttl: timedelta) -> int:
        """점유 후 `ttl`이 지난 작업을 실패 1회로 처리해 되돌린다(워커 비정상 종료 복구).

        `attempts`는 점유 때 이미 늘었으므로 바꾸지 않는다(policies.md > 4).
        """
        stmt = (
            select(EvalJob.id, EvalJob.trace_pk, EvalJob.attempts, EvalJob.locked_at)
            .where(EvalJob.status == EvalJobStatus.RUNNING, EvalJob.locked_at < now - ttl)
            .with_for_update(skip_locked=True)
        )
        async with self._sessionmaker() as session, session.begin():
            rows = (await session.execute(stmt)).all()
            for r in rows:
                job = ClaimedJob(r.id, r.trace_pk, r.attempts, r.locked_at)
                await _fail(session, job, JobError(STALE_LOCK_ERROR), now)
        return len(rows)

    async def fail(self, jobs: Sequence[ClaimedJob], error: JobError, now: datetime) -> None:
        """배치 전체를 실패로 처리한다(추론·저장 예외)."""
        async with self._sessionmaker() as session, session.begin():
            for job in jobs:
                await _fail(session, job, error, now)

    @staticmethod
    async def _transition(
        session: AsyncSession, job: ClaimedJob, now: datetime, **values: object
    ) -> None:
        await session.execute(_guarded(job).values(updated_at=now, **values))


def _guarded(job: ClaimedJob) -> Update:
    """점유 당시 그대로인 행만 바꾼다."""
    return update(EvalJob).where(
        EvalJob.id == job.id,
        EvalJob.status == EvalJobStatus.RUNNING,
        EvalJob.locked_at == job.locked_at,
    )


async def _fail(session: AsyncSession, job: ClaimedJob, error: JobError, now: datetime) -> None:
    delay = retry_delay(job.attempts, retryable=error.retryable)
    common = {"last_error": error.message, "locked_at": None, "locked_by": None, "updated_at": now}
    if delay is None:
        values = {"status": EvalJobStatus.FAILED, **common}
    else:
        values = {"status": EvalJobStatus.PENDING, "available_at": now + delay, **common}
    await session.execute(_guarded(job).values(**values))
