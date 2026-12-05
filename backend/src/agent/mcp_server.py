"""조회 전용 도구 5종을 MCP 서버(stdio)로 노출한다 — 수동 검증용(MCP Inspector).

    uv run python -m src.agent.mcp_server [--incident <incidentId>]

에이전트 루프는 같은 `ReadOnlyTools`를 프로세스 안에서 직접 부른다(ADR-007 직접 루프).
`--incident`를 주면 그 인시던트의 조사 범위를, 없으면 직전 24시간을 범위로 쓴다.
"""

import argparse
import asyncio
import json
import uuid
from typing import Any

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agent.scope import InvestigationScope
from src.agent.settings import get_agent_settings, read_only_sessionmaker
from src.agent.specs import TOOL_SPECS
from src.agent.tools import ReadOnlyTools
from src.shared.db import utc_now
from src.shared.models import Incident
from src.shared.models.enums import DetectorName, QualityMetric


def build_server(tools: ReadOnlyTools) -> Server[Any]:
    async def list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=s["name"], description=s["description"], input_schema=s["input_schema"]
                )
                for s in TOOL_SPECS
            ]
        )

    async def call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        result = await tools.call(params.name, dict(params.arguments or {}))
        text = json.dumps(result, ensure_ascii=False, default=str)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)], is_error="error" in result
        )

    return Server("driftsight-agent-tools", on_list_tools=list_tools, on_call_tool=call_tool)


async def scope_for(
    sessionmaker: async_sessionmaker[AsyncSession], incident_id: uuid.UUID | None
) -> InvestigationScope:
    now = utc_now()
    if incident_id is None:
        return InvestigationScope.for_incident(
            incident_id=None,
            metric=QualityMetric.QUALITY_SCORE.value,
            detector_name=DetectorName.FIXED_THRESHOLD.value,
            estimated_start_at=now,  # 범위 = 직전 24시간
            now=now,
        )
    async with sessionmaker() as session:
        incident = await session.scalar(select(Incident).where(Incident.id == incident_id))
    if incident is None:
        raise SystemExit(f"incident {incident_id} not found")
    return InvestigationScope.for_incident(
        incident_id=incident.id,
        metric=incident.metric,
        detector_name=incident.detector_name,
        estimated_start_at=incident.estimated_start_at or incident.detected_at,
        now=now,
    )


async def run(incident_id: uuid.UUID | None) -> None:
    settings = get_agent_settings()
    sessionmaker = read_only_sessionmaker(settings.agent_db_dsn.get_secret_value())
    scope = await scope_for(sessionmaker, incident_id)
    server = build_server(
        ReadOnlyTools(sessionmaker, scope, window_size_sec=settings.drift_window_seconds)
    )
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    parser = argparse.ArgumentParser(description="DriftSight read-only MCP tools (stdio)")
    parser.add_argument("--incident", type=uuid.UUID, default=None)
    asyncio.run(run(parser.parse_args().incident))


if __name__ == "__main__":
    main()
