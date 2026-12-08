"""Drift Monitor — 닫힌 창을 집계하고 판정기마다 `quality_windows`에 기록한다(policies.md > 3.4).

- 창 1개는 트랜잭션 1개다. 판정기·지표 쌍마다 1행을 남기고(8.2-8), 이미 있으면 건너뛴다.
- 표본 30건 미만·baseline 창 12개 미만이면 판정기 결과와 관계없이 보류로 기록한다.
- 판정기 예외(`DriftInputError`·`DriftConfigError`)는 그 쌍만 건너뛴다. 임베딩이 없으면
  임베딩 거리 판정만 빠지고 점수 기반 판정은 계속된다(policies.md > 6.2).
- `embedding_distance` 지표를 판정하면 창 집계·baseline 재조회 때 `embedding_model`과 같은
  `model_name`의 응답 임베딩을 함께 읽는다(erd.md > embeddings 비고).
- 같은 트랜잭션에서 `on_recorded` 훅(인시던트 생성·종료)을 부른다.
- 커밋 뒤에 `after_commit` 훅(알림 발송·에이전트 조사)을 부른다. 이 훅의 실패는 기록하고
  삼킨다. 창 기록과 인시던트는 이미 커밋되어 있다(policies.md > 3.6 발송 실패).
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from statistics import fmean

from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.drift import repository as repo
from src.drift.detectors import DetectorBinding
from src.drift.metrics import DriftMetrics
from src.drift.stats import split_by_window, window_stats
from src.drift.window import Window, due_windows
from src.interfaces.exceptions import DriftConfigError, DriftInputError
from src.interfaces.types import DriftVerdict, WindowStats
from src.shared.db import utc_now
from src.shared.models.enums import QualityMetric

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

MIN_SAMPLES = 30  # policies.md > 3.4 — 표본 30건 미만 판정 보류
BASELINE_WINDOWS = 12  # policies.md > 3.4 — 최근 정상 창 12개

DEFERRED: DriftVerdict = {"is_drift": False, "drift_score": None, "deferred": True, "detail": ""}


@dataclass(frozen=True)
class RecordedWindow:
    """이번 판정으로 새로 기록된 `quality_windows` 1행."""

    id: int
    binding: DetectorBinding
    window: Window
    record: repo.WindowRecord
    verdict: DriftVerdict


RecordedHook = Callable[[AsyncSession, Sequence[RecordedWindow]], Awaitable[None]]
AfterCommitHook = Callable[[Sequence[RecordedWindow]], Awaitable[None]]


def normalize(verdict: DriftVerdict) -> DriftVerdict:
    """보류면 `is_drift=false`·`drift_score=None`(interfaces.md > 7.4). 점수 없는 판정도 보류."""
    if verdict["deferred"] or verdict["drift_score"] is None:
        return {**DEFERRED, "detail": verdict["detail"]}
    return verdict


def to_record(
    binding: DetectorBinding,
    window: Window,
    current: WindowStats,
    verdict: DriftVerdict,
    computed_at: datetime,
) -> repo.WindowRecord:
    count = current["sample_count"]
    mean = round(fmean(current["scores"]), 4) if count else None
    rate = round(current["hallucination_rate"], 4) if count else None
    score = verdict["drift_score"]
    return repo.WindowRecord(
        metric=binding.metric,
        detector_name=binding.name,
        window_start=window.start,
        window_end=window.end,
        window_size_sec=window.size_sec,
        sample_count=count,
        # erd.md quality_windows — 지표에 해당하는 집계 컬럼만 채운다
        mean_score=Decimal(str(mean))
        if mean is not None and binding.metric == QualityMetric.QUALITY_SCORE
        else None,
        hallucination_rate=Decimal(str(rate))
        if rate is not None and binding.metric == QualityMetric.HALLUCINATION_RATE
        else None,
        drift_score=None if score is None else Decimal(str(round(score, 6))),
        detector_config=dict(binding.config) if binding.config else None,
        is_drift=verdict["is_drift"],
        computed_at=computed_at,
    )


class DriftMonitor:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        bindings: Sequence[DetectorBinding],
        *,
        window_sec: int,
        settle_sec: int,
        metrics: DriftMetrics | None = None,
        on_recorded: RecordedHook | None = None,
        after_commit: AfterCommitHook | None = None,
        embedding_model: str | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        if not bindings:
            raise ValueError("at least one detector binding is required")
        needs_embeddings = any(b.metric == QualityMetric.EMBEDDING_DISTANCE for b in bindings)
        if needs_embeddings and not embedding_model:
            raise ValueError("embedding_distance needs the embedding model name")
        # 임베딩 판정기가 없으면 벡터를 읽지 않는다(창마다 수백 건 × 384차원)
        self._embedding_model = embedding_model if needs_embeddings else None
        self._sessionmaker = sessionmaker
        self._bindings = list(bindings)
        self._window_sec = window_sec
        self._settle_sec = settle_sec
        self._metrics = metrics or DriftMetrics.create()
        self._on_recorded = on_recorded
        self._after_commit = after_commit
        self._now = now

    async def tick(self) -> list[RecordedWindow]:
        """판정할 창을 모두 판정한다. 스케줄러가 창마다 1회 부른다."""
        pairs = [(b.metric, b.name) for b in self._bindings]
        async with self._sessionmaker() as session:
            last = await repo.last_recorded_start(session, pairs, self._window_sec)
        windows = due_windows(
            self._now(),
            self._window_sec,
            self._settle_sec,
            last_recorded_start=last,
            max_windows=BASELINE_WINDOWS,
        )
        recorded: list[RecordedWindow] = []
        for window in windows:
            recorded.extend(await self.evaluate(window))
        return recorded

    async def evaluate(self, window: Window) -> list[RecordedWindow]:
        """창 1개를 판정기마다 기록한다. 이미 기록된 쌍은 건너뛴다."""
        recorded: list[RecordedWindow] = []
        async with self._sessionmaker() as session, session.begin():
            current = window_stats(
                window,
                await repo.samples(
                    session, window.start, window.end, embedding_model=self._embedding_model
                ),
                with_embeddings=self._embedding_model is not None,
            )
            computed_at = self._now()
            for binding in self._bindings:
                verdict = await self._judge(session, binding, window, current)
                if verdict is None:
                    continue
                record = to_record(binding, window, current, verdict, computed_at)
                row_id = await repo.insert_window(session, record)
                if row_id is None:
                    continue
                self._count(binding, verdict)
                recorded.append(RecordedWindow(row_id, binding, window, record, verdict))
            if recorded and self._on_recorded is not None:
                await self._on_recorded(session, recorded)
        if recorded and self._after_commit is not None:
            try:
                await self._after_commit(recorded)
            except Exception:
                logger.exception("drift after-commit hook failed for %s", window.start.isoformat())
        return recorded

    async def _judge(
        self,
        session: AsyncSession,
        binding: DetectorBinding,
        window: Window,
        current: WindowStats,
    ) -> DriftVerdict | None:
        with tracer.start_as_current_span("drift.evaluate") as span:
            span.set_attribute("app.drift.detector", binding.name)
            span.set_attribute("app.drift.window_sec", window.size_sec)
            verdict = await self._verdict(session, binding, window, current)
            if verdict is not None:
                span.set_attribute("app.drift.deferred", verdict["deferred"])
            return verdict

    async def _verdict(
        self,
        session: AsyncSession,
        binding: DetectorBinding,
        window: Window,
        current: WindowStats,
    ) -> DriftVerdict | None:
        if current["sample_count"] < MIN_SAMPLES:
            return {**DEFERRED, "detail": f"sample_count {current['sample_count']} < {MIN_SAMPLES}"}
        spans = await repo.baseline_windows(
            session,
            metric=binding.metric,
            detector=binding.name,
            window_sec=window.size_sec,
            before=window.start,
            limit=BASELINE_WINDOWS,
            min_samples=MIN_SAMPLES,
        )
        if len(spans) < BASELINE_WINDOWS:
            return {**DEFERRED, "detail": f"baseline {len(spans)} < {BASELINE_WINDOWS}"}
        baseline_windows = [Window(start, end) for start, end in spans]
        # baseline 벡터는 임베딩 판정기에만 필요하다 — 점수 판정기의 baseline은 점수만 읽는다
        wants_vectors = binding.metric == QualityMetric.EMBEDDING_DISTANCE
        model = self._embedding_model if wants_vectors else None
        baseline_samples = await repo.samples(
            session,
            min(w.start for w in baseline_windows),
            max(w.end for w in baseline_windows),
            embedding_model=model,
        )
        baseline = split_by_window(baseline_windows, baseline_samples, with_embeddings=bool(model))
        try:
            verdict = binding.detector.judge(current, baseline, binding.config)
        except (DriftInputError, DriftConfigError):
            logger.warning(
                "drift detector %s skipped for %s at %s",
                binding.name,
                binding.metric,
                window.start.isoformat(),
                exc_info=True,
            )
            return None
        return normalize(verdict)

    def _count(self, binding: DetectorBinding, verdict: DriftVerdict) -> None:
        labels = {"detector": binding.name, "metric": binding.metric}
        self._metrics.window_evaluated.add(1, {**labels, "deferred": verdict["deferred"]})
        if verdict["is_drift"]:
            self._metrics.detected.add(1, labels)
