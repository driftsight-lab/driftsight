"""원인 분석 조사 위임·결과 반영·알림 — policies.md > 3.5 · 3.6 · 4(`incidents`), api.md > 13.

에이전트 서비스는 읽기 전용 계정만 가지므로 쓰기는 모두 여기서 한다.

1. `OPEN` 인시던트를 `INVESTIGATING`으로 선점하고(조건부 갱신) 에이전트에 조사를 맡긴다.
   조사는 백그라운드 작업으로 돌려 창 판정 루프를 막지 않는다.
2. 응답의 도구 호출 기록·결론을 저장하고 `RESOLVED`로 닫은 뒤 원인 후보를 담아 알린다.
3. 에이전트가 없거나 응답하지 않으면 규칙 기반 결과로 같은 경로를 밟는다.
4. `INVESTIGATING`에 30분 넘게 머문 인시던트는 1분마다 찾아 폴백으로 닫는다.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.agent.result import FallbackReason, rule_based, scope_changes, top1_change_id
from src.agent.scope import InvestigationScope
from src.drift import repository as repo
from src.drift.monitor import RecordedWindow
from src.drift.notifications import NotifyStep
from src.shared.db import utc_now
from src.shared.models.enums import McpTool

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(minutes=30)  # policies.md > 2.3 — 에이전트 중단 복구
AGENT_TIMEOUT_SEC = STALE_AFTER.total_seconds()  # api.md > 13.2 — 호출자 타임아웃 30분
INVESTIGATION_ROUTE = "/internal/v1/investigations"


class AgentClient(Protocol):
    async def investigate(self, body: dict[str, Any]) -> dict[str, Any]: ...


class HttpAgentClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_sec: float = AGENT_TIMEOUT_SEC,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + INVESTIGATION_ROUTE
        self._client = client or httpx.AsyncClient(timeout=timeout_sec)

    async def investigate(self, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.post(self._url, json=body)
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data


class InvalidAgentResponse(ValueError):
    pass


def _parse_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise InvalidAgentResponse("time must be an ISO 8601 string")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def step_rows(steps: Any) -> list[dict[str, Any]]:
    """api.md 13.2 `steps[]` → `agent_steps` 행. 도구 이름은 DB CHECK 값만 받는다."""
    if not isinstance(steps, list):
        raise InvalidAgentResponse("steps must be a list")
    rows: list[dict[str, Any]] = []
    for i, step in enumerate(steps, start=1):
        if not isinstance(step, dict) or step.get("stepNo") != i:
            raise InvalidAgentResponse("steps must be numbered from 1")
        if step.get("toolName") not in set(McpTool):
            raise InvalidAgentResponse(f"unknown tool {step.get('toolName')!r}")
        rows.append(
            {
                "step_no": i,
                "tool_name": step["toolName"],
                "tool_args": step.get("toolArgs") or {},
                "tool_result": step.get("toolResult"),
                "error_message": step.get("errorMessage"),
                "input_tokens": step.get("inputTokens"),
                "output_tokens": step.get("outputTokens"),
                "created_at": _parse_time(step.get("createdAt")),
            }
        )
    return rows


class InvestigationStep:
    """Drift Monitor의 `after_commit` 훅이자 1분 주기 복구 작업."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        agent: AgentClient | None,
        notify: NotifyStep | None,
        *,
        stale_after: timedelta = STALE_AFTER,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._agent = agent
        self._notify = notify
        self._stale_after = stale_after
        self._now = now
        self._tasks: set[asyncio.Task[None]] = set()

    async def __call__(self, recorded: Sequence[RecordedWindow]) -> None:
        """창 기록 커밋 뒤 — 새로 열린 인시던트를 바로 조사에 넘긴다."""
        await self.sweep()

    async def sweep(self) -> None:
        now = self._now()
        async with self._sessionmaker() as session:
            stale = await repo.stale_investigations(session, now - self._stale_after)
        for incident in stale:
            logger.warning("investigation for %s timed out — rule-based result", incident.id)
            await self._finish(incident, *await self._fallback(incident, FallbackReason.TIMEOUT))
        async with self._sessionmaker() as session, session.begin():
            claimed = await repo.claim_open_incidents(session, now)
        for incident in claimed:
            task = asyncio.create_task(self.investigate(incident))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """진행 중인 조사 작업이 끝날 때까지 기다린다(종료·테스트용)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _scope(self, incident: repo.IncidentForAgent) -> InvestigationScope:
        return InvestigationScope.for_incident(
            incident_id=incident.id,
            metric=incident.metric,
            detector_name=incident.detector_name,
            estimated_start_at=incident.estimated_start_at or incident.detected_at,
            now=self._now(),
        )

    async def _fallback(
        self, incident: repo.IncidentForAgent, reason: FallbackReason
    ) -> tuple[dict[str, Any], bool, list[dict[str, Any]]]:
        async with self._sessionmaker() as session:
            changes = await scope_changes(session, self._scope(incident))
        return rule_based(changes, detected_at=incident.detected_at, reason=reason), True, []

    async def investigate(self, incident: repo.IncidentForAgent) -> None:
        try:
            outcome = await self._ask_agent(incident)
        except Exception:  # noqa: BLE001 — 저장 실패도 다음 복구 주기에 폴백으로 닫힌다
            logger.exception("investigation for %s failed", incident.id)
            return
        try:
            await self._finish(incident, *outcome)
        except Exception:  # noqa: BLE001
            logger.exception("saving investigation for %s failed", incident.id)

    async def _ask_agent(
        self, incident: repo.IncidentForAgent
    ) -> tuple[dict[str, Any], bool, list[dict[str, Any]]]:
        if self._agent is None:
            return await self._fallback(incident, FallbackReason.AGENT_UNAVAILABLE)
        body = {
            "incidentId": str(incident.id),
            "metric": incident.metric,
            "detectorName": incident.detector_name,
            "detectedAt": incident.detected_at.isoformat(),
            "estimatedStartAt": (incident.estimated_start_at or incident.detected_at).isoformat(),
        }
        try:
            data = await self._agent.investigate(body)
            result = data["result"]
            if not isinstance(result, dict) or not isinstance(data.get("fallback"), bool):
                raise InvalidAgentResponse("result must be an object")
            return result, data["fallback"], step_rows(data.get("steps", []))
        except httpx.TimeoutException:
            return await self._fallback(incident, FallbackReason.TIMEOUT)
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning("agent call for %s failed: %s", incident.id, type(exc).__name__)
            return await self._fallback(incident, FallbackReason.AGENT_UNAVAILABLE)

    async def _finish(
        self,
        incident: repo.IncidentForAgent,
        result: dict[str, Any],
        fallback: bool,
        steps: list[dict[str, Any]],
    ) -> None:
        start = result.get("estimated_start_at")
        async with self._sessionmaker() as session, session.begin():
            saved = await repo.save_investigation(
                session,
                incident.id,
                result=result,
                fallback=fallback,
                top1_change_id=top1_change_id(result),
                estimated_start_at=_parse_time(start) if start else None,
                steps=steps,
                at=self._now(),
            )
        if not saved:
            logger.info("incident %s closed before investigation finished", incident.id)
            return
        if self._notify is None:
            return
        async with self._sessionmaker() as session:
            notice = await repo.incident_notice(session, incident.id)
        if notice is not None:
            candidates = result.get("candidates") or []
            await self._notify.notify(notice, candidates[0] if candidates else None)
