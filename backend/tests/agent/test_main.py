"""에이전트 서비스 — 기동 설정과 요청 검증 (api.md > 13, DB 없음)."""

from pathlib import Path
from typing import Any

import httpx
import pytest

from src.agent.main import AgentRuntime, build_loop, create_app
from src.agent.settings import AgentSettings

REPO = Path(__file__).resolve().parents[3]


def settings(**kwargs: Any) -> AgentSettings:
    base: dict[str, Any] = {
        "database_url": "postgresql+asyncpg://u:p@localhost/db",
        "agent_db_dsn": "postgresql+asyncpg://driftsight_ro:p@localhost/db",
        "configs_dir": REPO / "configs",
    }
    return AgentSettings(**{**base, **kwargs})


def test_without_api_key_runs_rule_based_only() -> None:
    assert build_loop(settings(anthropic_api_key=""), None) is None  # type: ignore[arg-type]


def test_loop_uses_repo_prompt_and_priced_model() -> None:
    loop = build_loop(settings(anthropic_api_key="test-key"), None)  # type: ignore[arg-type]
    assert loop is not None
    assert loop._system.startswith("You are a root-cause analysis agent")  # noqa: SLF001
    with pytest.raises(Exception, match="no price"):
        build_loop(settings(anthropic_api_key="k", llm_judge_model="unknown-model"), None)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_health_and_invalid_request() -> None:
    app = create_app(AgentRuntime(None, None, 300))  # type: ignore[arg-type]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        assert (await client.get("/health")).json() == {"status": "UP"}
        bad = await client.post("/internal/v1/investigations", json={"incidentId": "x"})
    assert bad.status_code == 400 and bad.json()["error"] == "INVALID_REQUEST"
