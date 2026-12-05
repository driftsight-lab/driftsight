"""시드 고정 트래픽 생성기 (injection-scenarios.md > 4.1 traffic · 9.3, test-plan 8.5-15).

- 같은 시드 → 같은 질문 순서. 질문 집합을 시드로 섞고, 요청 수가 집합보다 많으면 같은 난수열로
  다시 섞어 이어 붙인다
- 요청 i의 예정 시각 = 시작 + i / rps. 응답을 기다리지 않고 예정 시각에 보낸다 — 생성 지연이
  다음 요청 시각을 밀면 회차마다 시점이 달라진다
- 주입 예정 시각 = 시작 + `at_minute`분. 시연 즉시 주입(`immediate`)이면 모두 시작 시각
"""

import asyncio
import json
import logging
import math
import random
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

Ask = Callable[[str], Awaitable[object]]
Sleep = Callable[[float], Awaitable[None]]
Clock = Callable[[], float]


def load_questions(path: Path) -> list[str]:
    """질문 집합 JSONL(`question` 필드)을 파일 순서대로 읽는다. 빈 질문은 건너뛴다."""
    questions: list[str] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                q = str(json.loads(line).get("question") or "").strip()
                if q:
                    questions.append(q)
    if not questions:
        raise ValueError(f"no questions in {path.name}")
    return questions


def request_count(rps: float, duration_min: int) -> int:
    return max(1, math.floor(rps * duration_min * 60))


def question_order(questions: Sequence[str], seed: int, count: int) -> list[str]:
    rng = random.Random(seed)
    order: list[str] = []
    while len(order) < count:
        batch = list(questions)
        rng.shuffle(batch)
        order.extend(batch)
    return order[:count]


def planned_times(start: datetime, minutes: Sequence[int], *, immediate: bool) -> list[datetime]:
    return [start if immediate else start + timedelta(minutes=m) for m in minutes]


@dataclass
class TrafficStats:
    sent: int = 0
    failed: int = 0
    tasks: list[asyncio.Task[None]] = field(default_factory=list)


async def run_traffic(
    ask: Ask,
    questions: Sequence[str],
    rps: float,
    *,
    stop: asyncio.Event,
    clock: Clock,
    sleep: Sleep = asyncio.sleep,
) -> TrafficStats:
    """`questions`를 rps 간격으로 보낸다. `stop`이 서면 남은 요청을 보내지 않는다.

    개별 요청 실패는 세고 넘어간다 — 감시 대상 응답 실패도 회차 데이터의 일부다.
    """
    stats = TrafficStats()
    t0 = clock()

    async def one(q: str) -> None:
        try:
            await ask(q)
        except Exception as exc:  # noqa: BLE001 — 실패 1건이 회차를 멈추지 않는다
            stats.failed += 1
            logger.warning("injection traffic request failed: %s", type(exc).__name__)

    for i, q in enumerate(questions):
        delay = t0 + i / rps - clock()
        if delay > 0:
            await sleep(delay)
        if stop.is_set():
            break
        stats.tasks.append(asyncio.create_task(one(q)))
        stats.sent += 1
    if stats.tasks:
        await asyncio.gather(*stats.tasks)
    return stats
