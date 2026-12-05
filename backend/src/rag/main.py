"""RAG 질의 API (:8000) — `rag.request` 루트 스팬 아래 검색·조립·생성 (telemetry.md > 3.1·3.2).

- `POST /chat {question}` → `{answer, traceId}`. traceId가 수집 후 `traces.trace_id`가 된다
- 오류 코드: api.md > 0.5 (400 INVALID_REQUEST · 502 EXTERNAL_API_ERROR ·
  503 EXTERNAL_API_UNAVAILABLE · 500 INTERNAL_ERROR). 내부 예외 메시지는 응답에 넣지 않는다
- 기동 시 설정 파일을 버전으로 등록한다. DB가 없어도 서비스는 응답한다(버전 id·검색 문맥만 빠짐)
- 코퍼스 검색은 `corpus_chunks`(pgvector). 적재는 `python -m src.rag.index_corpus`
- 요청 비용은 단가표(`configs/pricing/`)로 계산한다. 생성 모델이 단가표에 없으면 기동을 멈춘다
  (0으로 기록하면 비용 절감률이 부풀려진다 — ADR-025)
"""

import hmac
import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from src.rag.generate import (
    AnthropicClient,
    Generator,
    LlmCallError,
    LlmUnavailableError,
    ModelConfig,
    PromptTemplate,
    build_prompt,
)
from src.rag.injection.runner import (
    InjectionRunner,
    RunnerBusyError,
    RunNotStartableError,
    abort_orphaned_runs,
)
from src.rag.retrieve import (
    PgVectorIndex,
    RetrievalConfig,
    Retriever,
    SentenceTransformerEmbedder,
)
from src.sdk import attributes as A
from src.sdk import semconv
from src.sdk.attributes import content_attributes, sanitize, version_attributes
from src.sdk.cost import TableCostCalculator
from src.sdk.semconv import check_semconv_lock
from src.sdk.tracer import setup_tracing
from src.shared.config import BaseAppSettings
from src.shared.db import get_sessionmaker, utc_now, with_db_retry
from src.shared.version_registry import build_version_context, sync_versions
from src.shared.versioning import DIRECTORY_KIND, ConfigSnapshot, VersionContext, scan_configs

logger = logging.getLogger(__name__)

# 버전 원본 = Git configs/ 파일 (ADR-005). 키는 저장소 루트 기준 source_path
PROMPT_SOURCE = "configs/prompts/rag-qa-v1.md"
MODEL_SOURCE = "configs/models/rag-gen-v1.yaml"
RETRIEVAL_SOURCE = "configs/retrieval/rag-retrieval-v1.yaml"
PRICING_SOURCE = "configs/pricing/anthropic-v1.yaml"
CHAT_ROUTE = "/chat"
INJECTION_ROUTE = "/internal/v1/injections/{run_id}"


class RagSettings(BaseAppSettings):
    """RAG 서비스 설정 — 변수명은 docs/ops/env-setup.md."""

    anthropic_api_key: SecretStr | None = None
    llm_gen_model: str | None = None  # 원본은 버전 관리 모델 설정 (policies.md 미결정 P-8)
    embedding_repo: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str | None = None
    otel_exporter_otlp_endpoint: str = "http://otel-collector:4318"
    otel_service_name: str = "rag"
    configs_dir: Path = Path("configs")
    rag_corpus_path: Path | None = None
    git_commit: str | None = None  # 이미지 빌드 시 주입(Dockerfile ARG). 40자리 hex만 기록
    # 주입 실험 (ADR-026) — 토큰이 없으면 내부 실행 엔드포인트를 열지 않는다
    rag_internal_token: SecretStr | None = None
    rag_question_set_path: Path | None = None

    @field_validator(
        "anthropic_api_key",
        "embedding_revision",
        "rag_corpus_path",
        "git_commit",
        "rag_internal_token",
        "rag_question_set_path",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        """`.env.example`의 빈 선택값(`EMBEDDING_REVISION=`)은 미설정으로 본다."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("git_commit")
    @classmethod
    def _commit_sha(cls, value: str | None) -> str | None:
        return value if value and re.fullmatch(r"[0-9a-f]{40}", value) else None


@dataclass
class RagRuntime:
    retriever: Retriever
    generator: Generator
    template: PromptTemplate
    versions: VersionContext | None
    service_name: str
    tracer: trace.Tracer
    # 배포 설정 스냅샷 (prompt·model·retrieval) — 주입 교체의 기준과 회차 후 복원 대상
    deployed: dict[str, ConfigSnapshot] | None = None


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=32_000)


class ChatResponse(BaseModel):
    answer: str
    traceId: str  # noqa: N815 — API 응답은 camelCase (api.md > 0.1)


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code})


def _snapshots(settings: RagSettings) -> tuple[list[ConfigSnapshot], dict[str, ConfigSnapshot]]:
    """`configs/`를 스냅샷으로. source_path는 configs의 상위(저장소 루트·/app) 기준.

    버전 종류 디렉터리만 읽는다 — `scenarios/`(주입 시나리오)·`otel/`은 버전이 아니다.
    """
    configs_dir = settings.configs_dir.resolve()
    snaps = scan_configs([configs_dir / d for d in DIRECTORY_KIND], root=configs_dir.parent)
    return snaps, {s.source_path: s for s in snaps}


async def _register_versions(
    snaps: list[ConfigSnapshot],
    by_source: dict[str, ConfigSnapshot],
    actor: str,
    git_commit: str | None = None,
) -> VersionContext | None:
    async def op() -> VersionContext:
        async with get_sessionmaker()() as session, session.begin():
            refs = await sync_versions(session, snaps, actor=actor, git_commit=git_commit)
        refs_by_short = {k: refs[s.source_path] for k, s in by_source.items()}
        return build_version_context(
            refs_by_short, prompt=PROMPT_SOURCE, model=MODEL_SOURCE, retrieval=RETRIEVAL_SOURCE
        )

    try:
        return await with_db_retry(op)
    except Exception as exc:  # noqa: BLE001 — 감시가 감시 대상을 멈추지 않는다 (policies.md > 6.2)
        logger.warning("version registration skipped: %s", type(exc).__name__)
        return None


async def build_runtime(settings: RagSettings) -> RagRuntime:
    check_semconv_lock(settings.configs_dir)  # 고정 리비전과 SDK 매핑이 다르면 기동 중단
    snaps, by_source = _snapshots(settings)
    template = PromptTemplate(
        by_source[PROMPT_SOURCE].name, str(by_source[PROMPT_SOURCE].config["text"])
    )
    model_cfg = ModelConfig.from_config(by_source[MODEL_SOURCE].config)
    retrieval_cfg = RetrievalConfig.from_config(by_source[RETRIEVAL_SOURCE].config)
    pricing = by_source[PRICING_SOURCE]
    cost = TableCostCalculator(pricing.name, pricing.config)
    # 생성 모델이 단가표에 없으면 PricingNotFoundError로 기동을 멈춘다
    cost.calculate(model_cfg.model, {"input_tokens": 0, "output_tokens": 0})

    provider = setup_tracing(settings.otel_service_name, settings.otel_exporter_otlp_endpoint)
    if settings.anthropic_api_key is None:
        raise RuntimeError("ANTHROPIC_API_KEY is required for the RAG service")
    client = AnthropicClient(
        settings.anthropic_api_key.get_secret_value(), settings.llm_timeout_seconds
    )
    versions = await _register_versions(
        snaps, by_source, settings.otel_service_name, settings.git_commit
    )
    index = PgVectorIndex(  # 코퍼스는 `src.rag.index_corpus`로 미리 적재한다
        get_sessionmaker(),
        SentenceTransformerEmbedder(settings.embedding_repo, settings.embedding_revision),
        retrieval_cfg,
        versions.retrieval.id if versions else None,
    )
    return RagRuntime(
        retriever=Retriever(index, provider.get_tracer("driftsight.rag")),
        generator=Generator(client, model_cfg, cost=cost, tracer_provider=provider),
        template=template,
        versions=versions,
        service_name=settings.otel_service_name,
        tracer=provider.get_tracer("driftsight.rag"),
        deployed={
            "prompt": by_source[PROMPT_SOURCE],
            "model": by_source[MODEL_SOURCE],
            "retrieval": by_source[RETRIEVAL_SOURCE],
        },
    )


def _version_attrs(runtime: RagRuntime) -> dict[str, object]:
    v = runtime.versions
    if v is None:
        return {A.VERSION_PROMPT: runtime.template.name}
    return dict(
        version_attributes(
            prompt=v.prompt.name,
            model=v.model.name,
            retrieval=v.retrieval.name,
            prompt_id=v.prompt.id,
            model_id=v.model.id,
            retrieval_id=v.retrieval.id,
        )
    )


@dataclass(frozen=True)
class InjectionGate:
    """주입 회차 내부 실행 — 공유 토큰과 RAG 프로세스당 실행기 1개."""

    token: str
    runner: InjectionRunner


async def _build_injection(settings: RagSettings, rt: RagRuntime) -> InjectionGate | None:
    """토큰이 있을 때만 실행기를 만든다. 남아 있는 RUNNING 회차는 고아이므로 정리한다."""
    if settings.rag_internal_token is None:
        return None
    if settings.rag_question_set_path is None:
        logger.warning("RAG_QUESTION_SET_PATH is not set — injection runs will not start")
    try:
        aborted = await with_db_retry(lambda: abort_orphaned_runs(get_sessionmaker(), utc_now()))
        if aborted:
            logger.warning("aborted %d orphaned injection run(s)", aborted)
    except Exception as exc:  # noqa: BLE001 — DB가 없어도 RAG는 응답한다
        logger.warning("orphaned run cleanup skipped: %s", type(exc).__name__)
    runner = InjectionRunner(
        rt,
        get_sessionmaker(),
        settings.configs_dir.resolve(),
        settings.rag_question_set_path or Path("questions-not-configured.jsonl"),
    )
    return InjectionGate(settings.rag_internal_token.get_secret_value(), runner)


@dataclass(frozen=True)
class ChatOutcome:
    status: int
    answer: str | None
    trace_id: str
    error_code: str | None = None


async def answer_question(
    rt: RagRuntime, question: str, *, injection_run_id: str | None = None
) -> ChatOutcome:
    """`rag.request` 루트 스팬 아래 검색·조립·생성. HTTP 질의와 주입 트래픽이 같이 쓴다.

    `injection_run_id`가 있으면 `app.injection.run_id`를 남겨 수집 시 회차와 연결된다.
    """
    with rt.tracer.start_as_current_span(
        "rag.request", kind=SpanKind.SERVER, record_exception=False
    ) as span:
        span.set_attributes(
            sanitize(
                {
                    semconv.HTTP_REQUEST_METHOD: "POST",
                    semconv.HTTP_ROUTE: CHAT_ROUTE,
                    semconv.SERVICE_NAME: rt.service_name,
                    A.COST_USD: 0.0,  # 생성 성공 시 아래에서 실제 비용으로 덮어쓴다
                    A.COST_PRICING_VERSION: rt.generator.pricing_version,
                    A.INJECTION_RUN_ID: injection_run_id,
                    **_version_attrs(rt),  # type: ignore[dict-item]
                }
            )
        )
        status: int = 200
        answer: str | None = None
        error: tuple[str, BaseException] | None = None
        try:
            hits = await rt.retriever.retrieve(question)
            prompt = build_prompt(rt.template, question, hits, rt.tracer)
            result = await rt.generator.generate(prompt)
            answer = result.text
            span.set_attribute(A.COST_USD, result.cost_usd)
        except LlmUnavailableError as exc:
            status, error = 503, ("EXTERNAL_API_UNAVAILABLE", exc)
        except LlmCallError as exc:
            status, error = 502, ("EXTERNAL_API_ERROR", exc)
        except Exception as exc:  # noqa: BLE001 — 내부 오류는 메시지 없이 500
            status, error = 500, ("INTERNAL_ERROR", exc)
        span.set_attributes(
            sanitize(
                {
                    semconv.HTTP_RESPONSE_STATUS_CODE: status,
                    **content_attributes(question, answer),
                }
            )
        )
        trace_id = format(span.get_span_context().trace_id, "032x")
        if error is not None:
            code, failure = error
            span.set_attribute(semconv.EXCEPTION_TYPE, type(failure).__name__)
            span.set_status(Status(StatusCode.ERROR))
            logger.warning("chat failed: %s", type(failure).__name__)
            return ChatOutcome(status, None, trace_id, code)
    return ChatOutcome(status, answer, trace_id)


def create_app(
    runtime: RagRuntime | None = None, injection: "InjectionGate | None" = None
) -> FastAPI:
    """`runtime`·`injection`을 주면 그대로 쓰고(테스트), 없으면 기동 시 설정에서 만든다."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if runtime is None:
            settings = RagSettings()  # type: ignore[call-arg]
            app.state.runtime = await build_runtime(settings)
            app.state.injection = await _build_injection(settings, app.state.runtime)
        else:
            app.state.runtime = runtime
        yield
        if app.state.injection is not None:
            await app.state.injection.runner.shutdown()

    app = FastAPI(title="driftsight-rag", lifespan=lifespan)
    app.state.injection = injection

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()]
        return JSONResponse(status_code=400, content={"error": "INVALID_REQUEST", "fields": fields})

    @app.post(INJECTION_ROUTE, status_code=202, include_in_schema=False)
    async def start_injection(
        run_id: uuid.UUID,
        request: Request,
        x_internal_token: str | None = Header(default=None),
    ) -> JSONResponse:
        """콘솔 전용 회차 시작 (api.md > 9.2). 토큰 미설정이면 엔드포인트가 없는 것과 같다."""
        gate: InjectionGate | None = request.app.state.injection
        if gate is None:
            return _error(404, "NOT_FOUND")
        if x_internal_token is None or not hmac.compare_digest(
            x_internal_token.encode(), gate.token.encode()
        ):
            return _error(401, "UNAUTHORIZED")
        try:
            await gate.runner.start(run_id)
        except RunnerBusyError:
            return _error(409, "INJECTION_ALREADY_RUNNING")
        except RunNotStartableError:
            return _error(404, "INJECTION_RUN_NOT_FOUND")
        except Exception as exc:  # noqa: BLE001 — 버전 미등록·질문 집합 없음
            logger.warning("injection start failed: %s", type(exc).__name__)
            return _error(503, "INJECTION_UNAVAILABLE")
        return JSONResponse(status_code=202, content={"runId": str(run_id), "status": "RUNNING"})

    @app.post(CHAT_ROUTE, response_model=ChatResponse)
    async def chat(body: ChatRequest, request: Request) -> ChatResponse | JSONResponse:
        outcome = await answer_question(request.app.state.runtime, body.question)
        if outcome.error_code is not None:
            return _error(outcome.status, outcome.error_code)
        return ChatResponse(answer=outcome.answer or "", traceId=outcome.trace_id)

    return app


app = create_app()
