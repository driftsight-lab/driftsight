"""원인 분석 에이전트 서비스 — `python -m src.agent.main` (:8004, 내부 전용).

`POST /internal/v1/investigations`(api.md > 13.2)로 인시던트 1건을 조사하고 결과를 돌려준다.
DB는 읽기 전용 계정으로만 본다. 저장·상태 전이·알림은 호출자(Drift Monitor)가 한다.

API 키가 없으면 LLM 없이 규칙 기반 결과만 돌려준다(`fallback_reason=llm_error`).
"""

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agent.loop import AgentLoop, Investigation, LoopLimits, load_prompt
from src.agent.result import FallbackReason, rule_based, scope_changes
from src.agent.scope import InvestigationScope
from src.agent.settings import AgentSettings, get_agent_settings, read_only_sessionmaker
from src.agent.tools import ReadOnlyTools
from src.sdk.cost import TableCostCalculator
from src.shared.db import utc_now
from src.shared.models.enums import DetectorName, QualityMetric
from src.shared.versioning import load_snapshot
from src.worker.llm import AnthropicLLMClient
from src.worker.results import total_llm_spend_usd

logger = logging.getLogger("src.agent")

INVESTIGATION_ROUTE = "/internal/v1/investigations"
PROMPT_SOURCE = "agent/rca-v1.md"  # configs/ 기준
PRICING_SOURCE = "pricing/anthropic-v1.yaml"


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    incident_id: uuid.UUID = Field(alias="incidentId")
    metric: QualityMetric
    detector_name: DetectorName = Field(alias="detectorName")
    detected_at: datetime = Field(alias="detectedAt")
    estimated_start_at: datetime = Field(alias="estimatedStartAt")


@dataclass
class AgentRuntime:
    sessionmaker: async_sessionmaker[AsyncSession]
    loop: AgentLoop | None  # None이면 LLM 없이 규칙 기반 결과만
    window_size_sec: int


def build_loop(
    settings: AgentSettings, sessionmaker: async_sessionmaker[AsyncSession]
) -> AgentLoop | None:
    """에이전트 모델은 단가표에 있어야 한다(ADR-025). 키가 없으면 루프 없이 기동한다."""
    if settings.anthropic_api_key is None:
        logger.warning("ANTHROPIC_API_KEY is empty — investigations return rule-based results")
        return None
    root = settings.configs_dir.resolve()
    prompt = (root / PROMPT_SOURCE).read_text(encoding="utf-8")  # 버전 등록 대상이 아니다
    pricing = load_snapshot(root / PRICING_SOURCE, root=root.parent)
    cost = TableCostCalculator(pricing.name, pricing.config)
    cost.calculate(settings.llm_judge_model, {"input_tokens": 0, "output_tokens": 0})

    async def spent() -> Decimal:
        async with sessionmaker() as session:
            return await total_llm_spend_usd(session)

    return AgentLoop(
        AnthropicLLMClient(
            settings.anthropic_api_key.get_secret_value(), settings.llm_judge_timeout_seconds
        ),
        cost,
        model=settings.llm_judge_model,
        system_prompt=load_prompt(prompt),
        limits=LoopLimits(
            max_calls=settings.agent_max_calls,
            max_tokens=settings.agent_max_tokens,
            budget_usd=settings.llm_budget_usd,
            timeout_sec=settings.llm_judge_timeout_seconds,
        ),
        spent_usd=spent,
    )


def build_runtime(settings: AgentSettings) -> AgentRuntime:
    sessionmaker = read_only_sessionmaker(settings.agent_db_dsn.get_secret_value())
    return AgentRuntime(
        sessionmaker, build_loop(settings, sessionmaker), settings.drift_window_seconds
    )


async def investigate(runtime: AgentRuntime, req: InvestigationRequest) -> Investigation:
    scope = InvestigationScope.for_incident(
        incident_id=req.incident_id,
        metric=req.metric.value,
        detector_name=req.detector_name.value,
        estimated_start_at=req.estimated_start_at,
        now=utc_now(),
    )
    async with runtime.sessionmaker() as session:
        changes = await scope_changes(session, scope)
    if runtime.loop is None:
        result = rule_based(changes, detected_at=req.detected_at, reason=FallbackReason.LLM_ERROR)
        return Investigation(True, result, [])
    tools = ReadOnlyTools(runtime.sessionmaker, scope, window_size_sec=runtime.window_size_sec)
    return await runtime.loop.run(
        tools,
        scope,
        detected_at=req.detected_at,
        estimated_start_at=req.estimated_start_at,
        changes=changes,
    )


def create_app(runtime: AgentRuntime | None = None) -> FastAPI:
    """`runtime`을 주면 그대로 쓰고(테스트), 없으면 기동 시 환경 변수에서 만든다."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if runtime is None:
            app.state.runtime = build_runtime(get_agent_settings())
        yield

    app = FastAPI(
        title="driftsight-agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    if runtime is not None:
        app.state.runtime = runtime

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()]
        return JSONResponse(status_code=400, content={"error": "INVALID_REQUEST", "fields": fields})

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "UP"}

    @app.post(INVESTIGATION_ROUTE)
    async def run_investigation(body: InvestigationRequest, request: Request) -> JSONResponse:
        investigation = await investigate(request.app.state.runtime, body)
        return JSONResponse(content=investigation.body())

    return app


app = create_app()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(app, host="0.0.0.0", port=get_agent_settings().agent_port)  # noqa: S104


if __name__ == "__main__":
    main()
