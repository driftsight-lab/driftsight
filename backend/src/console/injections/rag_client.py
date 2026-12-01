"""RAG 내부 회차 시작 호출 (api.md > 12.3).

콘솔이 회차 행을 커밋한 뒤 RAG에 실행을 맡긴다. 응답은 상태 코드만 쓴다.
"""

import logging
import uuid
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

START_TIMEOUT_SECONDS = 10.0


class RunStarter(Protocol):
    async def start(self, run_id: uuid.UUID) -> int:
        """RAG 응답 상태 코드. 연결 실패는 0."""
        ...


class RagRunStarter:
    def __init__(self, base_url: str, token: str) -> None:
        self._base = base_url.rstrip("/")
        self._token = token

    async def start(self, run_id: uuid.UUID) -> int:
        url = f"{self._base}/internal/v1/injections/{run_id}"
        try:
            async with httpx.AsyncClient(timeout=START_TIMEOUT_SECONDS) as http:
                res = await http.post(url, headers={"X-Internal-Token": self._token})
        except httpx.HTTPError as exc:
            logger.warning("rag injection start failed: %s", type(exc).__name__)
            return 0
        return res.status_code
