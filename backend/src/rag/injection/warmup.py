"""회차 전 준비 트래픽 — 배포 설정으로 질의를 보내 baseline 창을 채운다 (policies.md > 3.4).

    # RAG 컨테이너 안에서 (RAG_QUESTION_SET_PATH 필요)
    python -m src.rag.injection.warmup --minutes 60 --rps 0.5 --seed 42

- baseline은 정상 창 12개(5분 창 기준 1시간)가 쌓여야 판정을 시작한다. 주입 전 구간이 그보다
  짧은 시나리오(SCN-001은 30분)는 새 환경에서 주입 시점에 판정이 보류된다
- 회차와 같은 트래픽 생성기(시드 고정 질문 순서·rps 간격)를 쓰고, RAG `/chat`으로 보낸다.
  회차가 아니므로 트레이스에 `app.injection.run_id`가 붙지 않는다
- 분·rps·시드는 기본값 없이 받는다 — 시나리오의 `traffic` 값과 맞춰 넘긴다
"""

import argparse
import asyncio
import logging
import time
from collections.abc import Sequence

import httpx

from src.rag.injection.traffic import (
    Clock,
    Sleep,
    TrafficStats,
    load_questions,
    question_order,
    request_count,
    run_traffic,
)

logger = logging.getLogger(__name__)

CHAT_PATH = "/chat"


async def warm_up(
    client: httpx.AsyncClient,
    questions: Sequence[str],
    *,
    minutes: int,
    rps: float,
    seed: int,
    clock: Clock = time.monotonic,
    sleep: Sleep = asyncio.sleep,
) -> TrafficStats:
    """`minutes` 동안 `rps` 간격으로 `/chat`에 질문을 보낸다. 2xx가 아니면 실패로 센다."""

    async def ask(q: str) -> object:
        resp = await client.post(CHAT_PATH, json={"question": q})
        resp.raise_for_status()
        return resp

    order = question_order(questions, seed, request_count(rps, minutes))
    return await run_traffic(ask, order, rps, stop=asyncio.Event(), clock=clock, sleep=sleep)


def _args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    p.add_argument("--minutes", type=int, required=True)
    p.add_argument("--rps", type=float, required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--url", default="http://localhost:8000", help="RAG 서비스 주소")
    args = p.parse_args(argv)
    if args.minutes <= 0 or args.rps <= 0:
        p.error("--minutes and --rps must be positive")
    return args


async def _main(argv: Sequence[str] | None = None) -> None:
    from src.rag.main import RagSettings

    args = _args(argv)
    path = RagSettings().rag_question_set_path  # type: ignore[call-arg]
    if path is None or not path.is_file():
        raise SystemExit("RAG_QUESTION_SET_PATH must point to the question set JSONL")
    questions = load_questions(path)
    logger.info(
        "warm-up %d requests over %d min (rps %s, seed %d)",
        request_count(args.rps, args.minutes),
        args.minutes,
        args.rps,
        args.seed,
    )
    # 클라이언트 타임아웃은 두지 않는다 — RAG가 생성 타임아웃·재시도로 끝낸다(policies.md > 6.1)
    async with httpx.AsyncClient(base_url=args.url, timeout=None) as client:
        stats = await warm_up(client, questions, minutes=args.minutes, rps=args.rps, seed=args.seed)
    logger.info("warm-up done: sent %d, failed %d", stats.sent, stats.failed)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main())
