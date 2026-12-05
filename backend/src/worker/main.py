"""워커 실행 진입점 — `python -m src.worker.main` (docker-compose.yml worker).

기동 시 탐지·임베딩 모델을 적재하고 검증한다. 실패하면 기동을 멈춘다(model-registry.md > 4).
그동안 검사 작업은 `PENDING`으로 남고 수집은 계속된다(policies.md > 6.2).

2단계 채점(`WORKER_LLM_STAGE_ENABLED=true`)은 `configs/`의 채점 프롬프트·단가표로 만든다.
채점 프롬프트와 단가표는 기동 시 버전으로 등록해 2단계 결과에 프롬프트 버전을 남긴다.
"""

import asyncio
import contextlib
import logging
import signal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.interfaces.protocols import Detector, Embedder
from src.sdk.cost import TableCostCalculator
from src.sdk.metrics import setup_metrics
from src.shared.db import get_sessionmaker, with_db_retry
from src.shared.models.evaluation import EMBEDDING_DIM
from src.shared.version_registry import sync_versions
from src.shared.versioning import ConfigSnapshot, load_snapshot
from src.worker.detector import LettuceDetectOnnxDetector, evaluator_key
from src.worker.embedder import SentenceTransformerEmbedder, check_dimension
from src.worker.judge import ClaudeJudge, JudgePrompt
from src.worker.llm import AnthropicLLMClient
from src.worker.loop import WorkerLoop
from src.worker.metrics import WorkerMetrics
from src.worker.queue import JobQueue
from src.worker.router import ThresholdSampleRouter
from src.worker.routing import RoutingPolicy, RoutingStep
from src.worker.settings import WorkerSettings, default_worker_id, get_worker_settings
from src.worker.stage1 import Stage1Handler
from src.worker.stage2 import Stage2Step

logger = logging.getLogger("src.worker")

# 저장소 루트 기준 source_path (rag 서비스와 같은 키)
JUDGE_PROMPT_SOURCE = "configs/prompts/judge-v1.md"
PRICING_SOURCE = "configs/pricing/anthropic-v1.yaml"
GEN_MODEL_SOURCE = "configs/models/rag-gen-v1.yaml"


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


def load_judge_configs(settings: WorkerSettings) -> dict[str, ConfigSnapshot]:
    root = settings.configs_dir.resolve().parent
    return {
        source: load_snapshot(root / source, root=root)
        for source in (JUDGE_PROMPT_SOURCE, PRICING_SOURCE, GEN_MODEL_SOURCE)
    }


def build_judge(settings: WorkerSettings, snaps: dict[str, ConfigSnapshot]) -> ClaudeJudge:
    """채점 모델은 생성 모델과 달라야 하고(ADR-015) 단가표에 있어야 한다(ADR-025)."""
    if settings.anthropic_api_key is None:
        raise ValueError("ANTHROPIC_API_KEY is required when WORKER_LLM_STAGE_ENABLED=true")
    gen_model = str(snaps[GEN_MODEL_SOURCE].config["model"])
    if settings.llm_judge_model == gen_model:
        raise ValueError(f"LLM_JUDGE_MODEL must differ from the generation model {gen_model}")
    prompt_snap, pricing = snaps[JUDGE_PROMPT_SOURCE], snaps[PRICING_SOURCE]
    return ClaudeJudge(
        AnthropicLLMClient(
            settings.anthropic_api_key.get_secret_value(), settings.llm_judge_timeout_seconds
        ),
        TableCostCalculator(pricing.name, pricing.config),
        model=settings.llm_judge_model,
        prompt=JudgePrompt.parse(prompt_snap.name, str(prompt_snap.config["text"])),
        max_tokens=settings.llm_judge_max_tokens,
        timeout_sec=settings.llm_judge_timeout_seconds,
    )


async def register_judge_versions(
    sessionmaker: async_sessionmaker[AsyncSession],
    snaps: dict[str, ConfigSnapshot],
    actor: str,
) -> int:
    """채점 프롬프트·단가표를 버전으로 등록하고 채점 프롬프트 버전 id를 돌려준다."""

    async def op() -> int:
        async with sessionmaker() as session, session.begin():
            refs = await sync_versions(
                session, [snaps[JUDGE_PROMPT_SOURCE], snaps[PRICING_SOURCE]], actor=actor
            )
        return refs[JUDGE_PROMPT_SOURCE].id

    return await with_db_retry(op)


async def build_stage2(
    settings: WorkerSettings,
    sessionmaker: async_sessionmaker[AsyncSession],
    metrics: WorkerMetrics,
) -> Stage2Step | None:
    if not settings.worker_llm_stage_enabled:
        logger.warning("WORKER_LLM_STAGE_ENABLED=false — stage 2 judging is off")
        return None
    snaps = load_judge_configs(settings)
    judge = build_judge(settings, snaps)
    prompt_version_id = await register_judge_versions(
        sessionmaker, snaps, settings.otel_service_name
    )
    return Stage2Step(
        judge,
        judge_prompt_version_id=prompt_version_id,
        budget_usd=settings.llm_budget_usd,
        # 마지막 채점 1건이 타임아웃까지 가도 점유 만료(stale lock) 전에 끝나도록
        deadline_seconds=settings.worker_stale_lock_seconds - settings.llm_judge_timeout_seconds,
        metrics=metrics,
    )


def build_loops(
    settings: WorkerSettings,
    sessionmaker: async_sessionmaker[AsyncSession],
    detector: Detector,
    embedder: Embedder | None,
    metrics: WorkerMetrics,
    stage2: Stage2Step | None = None,
) -> list[WorkerLoop]:
    """`WORKER_CONCURRENCY`개 루프가 모델을 공유한다(ONNX 세션은 스레드 안전)."""
    routing = RoutingStep(
        ThresholdSampleRouter(),
        RoutingPolicy(settings.worker_onnx_threshold, settings.worker_sample_rate),
        metrics,
    )
    handler = Stage1Handler(
        sessionmaker, detector, embedder, routing=routing, metrics=metrics, stage2=stage2
    )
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
    sessionmaker = get_sessionmaker()
    metrics = WorkerMetrics.create()
    stage2 = await build_stage2(settings, sessionmaker, metrics)
    loops = build_loops(settings, sessionmaker, detector, embedder, metrics, stage2)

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
