"""주입 회차 실행기 — 트래픽 재생 + 예정 시각별 설정 교체 (ADR-026, policies.md > 3.7).

회차 행(`injection_runs` RUNNING + `injection_events` 예정)은 콘솔이 만든다(api.md > 9.2).
실행기는 RAG 프로세스 안에서 한 번에 한 회차만 돈다 — 교체 대상이 RAG 메모리 설정이기 때문이다.

- 시작 시 시나리오 기준 설정(`baseline`)을 적용한다. 배포 설정과 같으면 아무것도 기록하지 않는다
- 이벤트마다 예정 시각까지 기다렸다가 교체한다. 교체가 실패하면 회차를 `ABORTED`로 끝낸다
- 지속 시간이 지나면 트래픽을 멈추고, 모든 이벤트가 적용됐으면 `COMPLETED`
- 어떤 경우든 끝나면 배포 설정으로 되돌린다(`<시나리오>:restore`)
- RAG가 회차 도중 종료되면 다음 기동 때 남은 `RUNNING` 회차를 `ABORTED`로 정리한다
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from opentelemetry import context as otel_context
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.rag.injection.runtime import InjectionError
from src.rag.injection.store import RunRecord, finish_run, load_run
from src.rag.injection.switcher import ConfigSwitcher
from src.rag.injection.traffic import load_questions, question_order, request_count, run_traffic
from src.shared.db import utc_now
from src.shared.models import InjectionRun
from src.shared.models.enums import InjectionStatus

if TYPE_CHECKING:  # main이 이 모듈을 import하므로 순환을 피한다
    from src.rag.main import RagRuntime

logger = logging.getLogger(__name__)

RUNTIME_KEYS = ("prompt", "model", "top_k", "index_drop_ratio")


class RunnerBusyError(RuntimeError):
    """이미 다른 회차를 실행 중이다."""


class RunNotStartableError(LookupError):
    """회차가 없거나 `RUNNING`이 아니다."""


class InjectionRunner:
    def __init__(
        self,
        runtime: "RagRuntime",
        sessions: async_sessionmaker[AsyncSession],
        configs_dir: Path,
        questions_path: Path,
        *,
        now: Callable[[], datetime] = utc_now,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.rt = runtime
        self._sessions = sessions
        self.configs_dir = configs_dir
        self.questions_path = questions_path
        self._now = now
        self._clock = clock
        self._sleep = sleep
        self._switcher: ConfigSwitcher | None = None
        self.task: asyncio.Task[InjectionStatus] | None = None

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def _get_switcher(self) -> ConfigSwitcher:
        if self._switcher is None:
            self._switcher = ConfigSwitcher(self.rt, self._sessions, self.configs_dir)
        return self._switcher

    async def start(self, run_id: uuid.UUID) -> None:
        """회차를 백그라운드로 시작한다. 시작 전 검사 실패는 예외로 알린다."""
        if self.busy:
            raise RunnerBusyError(str(run_id))
        async with self._sessions() as session:
            run = await load_run(session, run_id)
        if run is None or run.status != InjectionStatus.RUNNING.value:
            raise RunNotStartableError(str(run_id))
        switcher = self._get_switcher()  # 버전 미등록이면 InjectionError
        questions = load_questions(self.questions_path)  # 질문 집합이 없으면 시작하지 않는다
        self.task = asyncio.create_task(self._execute(run, switcher, questions))

    async def _wait_until(self, at: datetime) -> None:
        delay = (at - self._now()).total_seconds()
        if delay > 0:
            await self._sleep(delay)

    async def _execute(
        self, run: RunRecord, switcher: ConfigSwitcher, questions: list[str]
    ) -> InjectionStatus:
        sid, run_key = run.scenario_id, str(run.id)
        stop = asyncio.Event()
        traffic: asyncio.Task[object] | None = None
        status = InjectionStatus.ABORTED
        try:
            baseline = {k: run.baseline[k] for k in RUNTIME_KEYS if k in run.baseline}
            await switcher.apply(baseline, actor=f"{sid}:baseline", now=self._now())

            rps = float(run.traffic["rps"])
            duration = int(run.traffic["duration_min"])
            order = question_order(questions, run.seed, request_count(rps, duration))

            async def ask(q: str) -> object:
                from src.rag.main import answer_question

                # 요청마다 새 트레이스로 시작한다 — 회차 태스크가 이어받은 컨텍스트에 스팬이 있으면
                # 모든 rag.request가 한 트레이스에 묶여 Ingest가 ROOT_SPAN_MISSING으로 거부한다
                token = otel_context.attach(otel_context.Context())
                try:
                    return await answer_question(self.rt, q, injection_run_id=run_key)
                finally:
                    otel_context.detach(token)

            traffic = asyncio.create_task(
                run_traffic(ask, order, rps, stop=stop, clock=self._clock, sleep=self._sleep)
            )
            for event in run.events:
                await self._wait_until(event.planned_at)
                await switcher.apply(event.change, actor=sid, now=self._now(), event_id=event.id)
                logger.info("injection %s applied event %d", sid, event.id)
            await self._wait_until(run.started_at + timedelta(minutes=duration))
            status = InjectionStatus.COMPLETED
        except InjectionError as exc:
            logger.warning("injection %s aborted: %s", sid, exc)
        except asyncio.CancelledError:
            logger.warning("injection %s cancelled", sid)
        except Exception as exc:  # noqa: BLE001 — 어떤 실패든 회차를 ABORTED로 닫는다
            logger.warning("injection %s failed: %s", sid, type(exc).__name__)
        finally:
            stop.set()
            if traffic is not None:
                await asyncio.gather(traffic, return_exceptions=True)
            try:
                await switcher.restore(actor=f"{sid}:restore", now=self._now())
            except Exception as exc:  # noqa: BLE001 — 복원 실패도 회차 종료는 기록한다
                logger.error("injection %s restore failed: %s", sid, type(exc).__name__)
            async with self._sessions() as session, session.begin():
                await finish_run(session, run.id, status, now=self._now())
        return status

    async def shutdown(self) -> None:
        """RAG 종료 시 진행 중 회차를 중단(ABORTED)하고 설정을 되돌린다."""
        if self.busy and self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


async def abort_orphaned_runs(sessions: async_sessionmaker[AsyncSession], now: datetime) -> int:
    """기동 시점의 `RUNNING` 회차는 실행기가 없는 고아다 — `ABORTED`로 닫는다."""
    async with sessions() as session, session.begin():
        ids = (
            (
                await session.execute(
                    select(InjectionRun.id).where(
                        InjectionRun.status == InjectionStatus.RUNNING.value
                    )
                )
            )
            .scalars()
            .all()
        )
        if ids:
            await session.execute(
                update(InjectionRun)
                .where(InjectionRun.id.in_(ids))
                .values(status=InjectionStatus.ABORTED.value, ended_at=now, updated_at=now)
            )
    return len(ids)
