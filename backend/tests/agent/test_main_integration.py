"""조사 API를 읽기 전용 계정으로 실행 (PostgreSQL 필요) — api.md > 13.2."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.agent.loop import AgentLoop, LoopLimits
from src.agent.main import AgentRuntime, create_app
from src.agent.settings import read_only_sessionmaker
from src.interfaces.stubs import RecordedLLMClient
from src.shared.config import get_settings
from src.shared.db import create_engine
from src.shared.models import VersionChange
from tests.agent.test_loop import FlatCost
from tests.console.dbutil import add_version
from tests.worker.factory import upgrade_head

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

RO_PASSWORD = "agent-main-it-dummy"  # 임시 컨테이너용 더미
NOW = datetime.now(UTC).replace(microsecond=0)
DETECTED = NOW - timedelta(minutes=10)
START = NOW - timedelta(minutes=20)


def _ro_dsn() -> str:
    base = urlsplit(get_settings().database_url.get_secret_value())
    netloc = f"driftsight_ro:{RO_PASSWORD}@{base.hostname}:{base.port}"
    return urlunsplit((base.scheme, netloc, base.path, "", ""))


@pytest_asyncio.fixture
async def change_id() -> AsyncIterator[int]:
    get_settings.cache_clear()
    upgrade_head()
    engine = create_engine(get_settings())
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE agent_steps, incidents, version_changes, versions "
                "RESTART IDENTITY CASCADE"
            )
        )
        await conn.execute(text(f"ALTER ROLE driftsight_ro LOGIN PASSWORD '{RO_PASSWORD}'"))
    async with async_sessionmaker(engine)() as s, s.begin():
        v1 = await add_version(s, "prompt", "rag-qa-v1")
        v2 = await add_version(s, "prompt", "rag-qa-v1-terse")
        change = VersionChange(
            kind="prompt",
            from_version_id=v1,
            to_version_id=v2,
            source="injection",
            changed_at=START,
        )
        s.add(change)
        await s.flush()
        cid = change.id
    await engine.dispose()
    yield cid


def _body() -> dict[str, str]:
    return {
        "incidentId": str(uuid.uuid4()),
        "metric": "quality_score",
        "detectorName": "fixed_threshold",
        "detectedAt": DETECTED.isoformat(),
        "estimatedStartAt": START.isoformat(),
    }


async def _post(runtime: AgentRuntime) -> dict[str, object]:
    transport = httpx.ASGITransport(app=create_app(runtime))
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as client:
        response = await client.post("/internal/v1/investigations", json=_body())
    assert response.status_code == 200
    body: dict[str, object] = response.json()
    return body


async def test_without_llm_returns_rule_based_result(change_id: int) -> None:
    ro = read_only_sessionmaker(_ro_dsn())
    body = await _post(AgentRuntime(ro, None, 300))
    result = body["result"]
    assert isinstance(result, dict)
    assert body["fallback"] is True and body["steps"] == []
    assert result["fallback_reason"] == "llm_error"
    assert [c["change_id"] for c in result["candidates"]] == [change_id]


async def test_notification_change_is_not_a_cause(change_id: int) -> None:
    """policies.md > 3.3 — 감지 직전 알림 설정 변경이 있어도 원인 후보는 프롬프트 변경이다."""
    engine = create_engine(get_settings())
    async with async_sessionmaker(engine)() as s, s.begin():
        n1 = await add_version(s, "notification", "notification-on-c30")
        s.add(
            VersionChange(
                kind="notification",
                from_version_id=None,
                to_version_id=n1,
                source="console",
                actor="admin",
                changed_at=DETECTED - timedelta(minutes=1),
            )
        )
    await engine.dispose()

    body = await _post(AgentRuntime(read_only_sessionmaker(_ro_dsn()), None, 300))
    result = body["result"]
    assert isinstance(result, dict)
    assert [c["change_id"] for c in result["candidates"]] == [change_id]


async def test_agent_conclusion_with_tool_steps(change_id: int) -> None:
    ro = read_only_sessionmaker(_ro_dsn())
    conclusion = {
        "candidates": [{"change_id": change_id, "confidence": 0.9, "evidence": "직후 하락"}],
        "summary": "프롬프트 변경이 원인으로 보인다.",
        "estimated_start_at": None,
    }
    llm = RecordedLLMClient(
        tool_responses=[
            {
                "kind": "tool_use",
                "tool_name": "list_version_changes",
                "tool_args": {"from": START.isoformat(), "to": NOW.isoformat()},
                "usage": {"input_tokens": 500, "output_tokens": 20},
            },
            {
                "kind": "final",
                "text": json.dumps(conclusion),
                "usage": {"input_tokens": 900, "output_tokens": 80},
            },
        ]
    )

    async def spent() -> Decimal:
        return Decimal("0")

    loop = AgentLoop(
        llm, FlatCost(), model="m", system_prompt="S", limits=LoopLimits(), spent_usd=spent
    )
    body = await _post(AgentRuntime(ro, loop, 300))

    assert body["fallback"] is False
    (step,) = body["steps"]  # type: ignore[misc]
    assert step["toolName"] == "list_version_changes" and step["errorMessage"] is None
    assert [c["changeId"] for c in step["toolResult"]["changes"]] == [change_id]
    result = body["result"]
    assert isinstance(result, dict)
    assert result["candidates"][0]["label"] == "prompt: rag-qa-v1 → rag-qa-v1-terse"
    assert result["usage"]["calls"] == 1 and result["usage"]["input_tokens"] == 1400
