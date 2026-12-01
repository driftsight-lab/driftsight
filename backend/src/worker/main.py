"""워커 실행 진입점 — `python -m src.worker.main` (docker-compose.yml worker).

기동 시 탐지·임베딩 모델을 적재하고 검증한다. 실패하면 기동을 멈춘다(model-registry.md > 4).
그동안 검사 작업은 `PENDING`으로 남고 수집은 계속된다(policies.md > 6.2).
"""

import asyncio
import contextlib
import logging
import signal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.interfaces.protocols import Detector, Embedder
from src.sdk.metrics import setup_metrics
from src.shared.db import get_sessionmaker
from src.shared.models.evaluation import EMBEDDING_DIM
from src.worker.detector import LettuceDetectOnnxDetector, evaluator_key
from src.worker.embedder import SentenceTransformerEmbedder, check_dimension
from src.worker.loop import WorkerLoop
from src.worker.metrics import WorkerMetrics
from src.worker.queue import JobQueue
from src.worker.router import ThresholdSampleRouter
from src.worker.routing import RoutingPolicy, RoutingStep
from src.worker.settings import WorkerSettings, default_worker_id, get_worker_settings
from src.worker.stage1 import Stage1Handler

logger = logging.getLogger("src.worker")


def load_models(settings: WorkerSettings) -> tuple[Detector, Embedder]:
    """고정 리비전 모델만 적재한다. 리비전이 비어 있으면 기동하지 않는다(model-registry.md > 1)."""
    if not settings.detector_revision or not settings.embedding_revision:
        raise ValueError("DETECTOR_REVISION and EMBEDDING_REVISION must be pinned")
    detector = LettuceDetectOnnxDetector(
        settings.detector_onnx_dir,
        evaluator_key(settings.detector_revision, settings.detector_format),
    )
    embedder = SentenceTransformerEmbedder(settings.embedding_repo, settings.embedding_revision)
    check_dimension(embedder, EMBEDDING_DIM)
    return detector, embedder


def build_loops(
    settings: WorkerSettings,
    sessionmaker: async_sessionmaker[AsyncSession],
    detector: Detector,
    embedder: Embedder | None,
    metrics: WorkerMetrics,
) -> list[WorkerLoop]:
    """`WORKER_CONCURRENCY`개 루프가 모델을 공유한다(ONNX 세션은 스레드 안전)."""
    routing = RoutingStep(
        ThresholdSampleRouter(),
        RoutingPolicy(settings.worker_onnx_threshold, settings.worker_sample_rate),
        metrics,
    )
    handler = Stage1Handler(sessionmaker, detector, embedder, routing=routing, metrics=metrics)
    worker_id = default_worker_id()
    return [
        WorkerLoop(
            JobQueue(sessionmaker, f"{worker_id}#{i}"[:100]),
            handler,
            batch_size=settings.worker_batch_size,
            batch_wait_seconds=settings.worker_batch_wait_seconds,
            poll_interval_seconds=settings.worker_poll_interval_seconds,
            stale_lock_seconds=settings.worker_stale_lock_seconds,
            metrics=metrics,
        )
        for i in range(settings.worker_concurrency)
    ]


async def run(settings: WorkerSettings) -> None:
    if settings.otel_exporter_otlp_endpoint:
        setup_metrics(settings.otel_service_name, settings.otel_exporter_otlp_endpoint)
    if settings.worker_sample_rate == 0:
        logger.warning("WORKER_SAMPLE_RATE=0 — miss rate cannot be estimated (policies.md > 3.2)")
    detector, embedder = load_models(settings)
    logger.info("worker started: evaluator_key=%s embedding=%s", detector.name, embedder.name)
    loops = build_loops(settings, get_sessionmaker(), detector, embedder, WorkerMetrics.create())

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows 이벤트 루프는 미지원
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    await asyncio.gather(*(loop.run(stop) for loop in loops))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(run(get_worker_settings()))
    except Exception:
        logger.exception("worker stopped — eval jobs stay PENDING until restart")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
