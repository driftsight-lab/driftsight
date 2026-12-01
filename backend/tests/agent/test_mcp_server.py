"""MCP 서버 — 도구 목록이 명세와 같고 호출 결과를 그대로 돌려준다(수동 검증 경로)."""

import json

import pytest
from mcp import Client

from src.agent.mcp_server import build_server
from src.agent.specs import TOOL_SPECS
from src.shared.models.enums import McpTool
from tests.agent.test_tools import tools


@pytest.mark.asyncio
async def test_mcp_server_lists_specs_and_returns_tool_result() -> None:
    async with Client(build_server(tools())) as client:
        listed = await client.list_tools()
        assert [t.name for t in listed.tools] == [s["name"] for s in TOOL_SPECS]
        result = await client.call_tool(McpTool.GET_JUDGE_FEEDBACK.value, {"traceId": "x"})
    assert result.is_error is True
    assert "32 lowercase hex" in json.loads(result.content[0].text)["error"]
