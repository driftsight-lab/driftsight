"""회차 전 준비 트래픽 — 요청 수·질문 순서·실패 집계·인자 검사."""

import json

import httpx
import pytest

from src.rag.injection.traffic import question_order
from src.rag.injection.warmup import _args, warm_up

QUESTIONS = [f"q{i}" for i in range(10)]


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, delay: float) -> None:
        self.t += delay


@pytest.mark.asyncio
async def test_sends_rps_times_minutes_in_seed_order_and_counts_failures() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = json.loads(request.content)["question"]
        seen.append(q)
        assert request.url.path == "/chat"
        return httpx.Response(503 if len(seen) == 2 else 200, json={})

    clock = Clock()
    async with httpx.AsyncClient(
        base_url="http://rag", transport=httpx.MockTransport(handler)
    ) as client:
        stats = await warm_up(
            client, QUESTIONS, minutes=1, rps=0.1, seed=42, clock=clock, sleep=clock.sleep
        )

    assert stats.sent == 6 and stats.failed == 1  # 0.1rps × 60초, 2번째 503
    assert seen == question_order(QUESTIONS, 42, 6)
    assert clock.t == 50.0  # 마지막 요청 예정 시각 = 5 / 0.1


def test_args_require_minutes_rps_seed_and_reject_non_positive() -> None:
    args = _args(["--minutes", "60", "--rps", "0.5", "--seed", "42"])
    assert (args.minutes, args.rps, args.seed) == (60, 0.5, 42)
    with pytest.raises(SystemExit):
        _args(["--minutes", "60", "--rps", "0.5"])
    with pytest.raises(SystemExit):
        _args(["--minutes", "0", "--rps", "0.5", "--seed", "42"])
