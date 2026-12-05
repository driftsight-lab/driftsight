"""계측 오버헤드 측정 (telemetry.md > 8, test-plan.md > 8.3-2).

RAG 질의 앱(`src.rag.main.create_app`)을 로컬 HTTP 서버로 띄우고 세 비교군의 응답 지연을 잰다.

- ① `off`: No-op 트레이서 — 스팬을 만들지 않는다
- ② `on`: 배치 전송 트레이서 → 가동 중인 Collector
- ③ `collector_down`: 배치 전송 트레이서 → 닫힌 포트 (재시도 후 드롭 경로)

생성 호출은 고정 지연 가짜 구현이다. 계측 비용은 LLM 지연에 더해지는 값이므로 실제 호출 없이
분리해 잴 수 있다. 검색은 프로세스 메모리 색인(해시 임베딩)이라 DB·모델 다운로드가 필요 없다.

실행 (backend/ 에서, Collector가 4319에 떠 있을 때):
    uv run python -m src.sdk.overhead --collector http://localhost:4319 \
        --questions ../model/src/data/processed/ms_marco/questions_eval_v1.jsonl \
        --out ../docs/experiments/results/overhead/20261201-sdk-overhead-s42/metrics.json
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import random
import socket
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean, pstdev
from typing import Any

import httpx
import numpy as np
import uvicorn
import yaml
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

from src.rag.generate import Completion, Generator, ModelConfig, PromptTemplate
from src.rag.main import RagRuntime, create_app
from src.rag.retrieve import RetrievalConfig, Retriever, VectorIndex
from src.sdk.cost import TableCostCalculator
from src.sdk.tracer import build_tracer_provider

CONDITIONS = ("off", "on", "collector_down")
DEAD_ENDPOINT = "http://127.0.0.1:9"  # discard 포트 — 연결이 거부되어 드롭 경로를 탄다
EMBED_DIM = 64
SYNTHETIC_WORDS = [
    "cost",
    "frame",
    "basement",
    "movie",
    "filmed",
    "tuna",
    "salary",
    "capital",
    "river",
    "height",
    "weather",
]
ANSWER = (
    "Based on the retrieved passages, the answer depends on the details given in the context. "
    "The passages describe typical ranges and conditions, and the most relevant figure is quoted."
)


class HashEmbedder:
    """단어 해시 bag-of-words 임베딩 — 모델 다운로드 없이 결정적으로 동작한다."""

    name = "hash-embedder"

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), EMBED_DIM), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in text.lower().split():
                out[row, int(hashlib.md5(word.encode()).hexdigest(), 16) % EMBED_DIM] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1.0, norms)


class FixedDelayClient:
    """고정 지연 후 같은 응답을 돌려주는 생성 클라이언트."""

    def __init__(self, delay_seconds: float, model: str) -> None:
        self.delay_seconds = delay_seconds
        self.model = model

    async def complete(self, *, prompt: str, model: str, max_tokens: int) -> Completion:
        await asyncio.sleep(self.delay_seconds)
        return Completion(ANSWER, len(prompt) // 4, len(ANSWER) // 4, model, ("end_turn",))


class CountingExporter(SpanExporter):
    """감싼 익스포터의 성공·실패 스팬 수를 센다(드롭 확인용)."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner
        self.exported = 0
        self.failed = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            result = self._inner.export(spans)
        except Exception:
            self.failed += len(spans)
            raise
        if result == SpanExportResult.SUCCESS:
            self.exported += len(spans)
        else:
            self.failed += len(spans)
        return result

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._inner.force_flush(timeout_millis)


def percentile(values: Sequence[float], q: float) -> float:
    """최근접 순위 백분위수(q는 0~100). 빈 입력은 거부한다."""
    if not values:
        raise ValueError("percentile of empty sequence")
    ordered = sorted(values)
    rank = max(1, int(np.ceil(q / 100 * len(ordered))))
    return ordered[rank - 1]


def summarize(latencies_ms: Sequence[float]) -> dict[str, float]:
    return {
        "p50_ms": round(percentile(latencies_ms, 50), 3),
        "p95_ms": round(percentile(latencies_ms, 95), 3),
        "mean_ms": round(mean(latencies_ms), 3),
    }


@dataclass
class Tracing:
    """비교군 하나의 트레이서 구성. `counter`는 계측 켬일 때만 있다."""

    provider: trace.TracerProvider
    counter: CountingExporter | None = None
    _sdk: TracerProvider | None = field(default=None, repr=False)

    def shutdown(self) -> None:
        if self._sdk is not None:
            self._sdk.shutdown()


def make_tracing(
    condition: str,
    collector: str,
    exporter_factory: Callable[[str], SpanExporter] | None = None,
) -> Tracing:
    """`off`는 No-op, 나머지는 운영과 같은 배치 전송 TracerProvider(`build_tracer_provider`)."""
    if condition == "off":
        return Tracing(trace.NoOpTracerProvider())
    endpoint = collector if condition == "on" else DEAD_ENDPOINT
    factory = exporter_factory or (
        lambda ep: OTLPSpanExporter(endpoint=f"{ep.rstrip('/')}/v1/traces")
    )
    counter = CountingExporter(factory(endpoint))
    sdk = build_tracer_provider("rag-overhead", counter)
    return Tracing(sdk, counter, sdk)


def build_runtime(
    tracing: Tracing,
    docs: Sequence[dict[str, Any]],
    delay_seconds: float,
    pricing: dict[str, Any],
    model: str,
) -> RagRuntime:
    cfg = RetrievalConfig(top_k=4, chunk_size=200)
    index = VectorIndex(HashEmbedder(), cfg)
    index.build(docs)
    tracer = tracing.provider.get_tracer("driftsight.rag")
    return RagRuntime(
        retriever=Retriever(index, tracer),
        generator=Generator(
            FixedDelayClient(delay_seconds, model),
            ModelConfig("anthropic", model, 256),
            cost=TableCostCalculator("pricing-overhead", pricing),
            tracer_provider=tracing.provider,
        ),
        template=PromptTemplate(
            "rag-qa-v1", "Context:\n{contexts}\n\nQuestion: {question}\nAnswer:"
        ),
        versions=None,
        service_name="rag",
        tracer=tracer,
    )


async def send_requests(
    client: httpx.AsyncClient, questions: Sequence[str], n: int
) -> tuple[list[float], int]:
    """질문을 순서대로(필요하면 되풀이) n회 보내고 (지연 ms 목록, 200 아닌 응답 수)."""
    latencies: list[float] = []
    errors = 0
    for i in range(n):
        start = time.perf_counter()
        resp = await client.post("/chat", json={"question": questions[i % len(questions)]})
        latencies.append((time.perf_counter() - start) * 1000)
        errors += resp.status_code != 200
    return latencies, errors


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def measure_over_http(
    runtime: RagRuntime, questions: Sequence[str], warmup: int, n: int
) -> tuple[list[float], int]:
    """앱을 uvicorn으로 띄우고 실제 HTTP로 예열 → 측정한다."""
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(runtime), host="127.0.0.1", port=port, log_level="warning")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            await send_requests(client, questions, warmup)
            return await send_requests(client, questions, n)
    finally:
        server.should_exit = True
        await task


def condition_order(repeat: int) -> list[str]:
    """반복마다 비교군 순서를 한 칸씩 돌려 순서 효과(예열·캐시)를 섞는다."""
    k = repeat % len(CONDITIONS)
    return list(CONDITIONS[k:] + CONDITIONS[:k])


def aggregate(runs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """반복별 결과 → 비교군별 p95 평균·편차와 off 대비 차이."""
    out: dict[str, Any] = {}
    for cond in CONDITIONS:
        rows = [r for r in runs if r["condition"] == cond]
        p95 = [r["p95_ms"] for r in rows]
        out[cond] = {
            "p50_ms_mean": round(mean(r["p50_ms"] for r in rows), 3),
            "p95_ms_mean": round(mean(p95), 3),
            "p95_ms_std": round(pstdev(p95), 3),
            "mean_ms_mean": round(mean(r["mean_ms"] for r in rows), 3),
            "errors": sum(r["errors"] for r in rows),
        }
    base = out["off"]["p95_ms_mean"]
    for cond in ("on", "collector_down"):
        out[cond]["p95_diff_vs_off_ms"] = round(out[cond]["p95_ms_mean"] - base, 3)
    return out


def load_jsonl(path: Path, key: str, limit: int) -> list[str]:
    values: list[str] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                values.append(str(json.loads(line)[key]))
            if len(values) >= limit:
                break
    return values


def synthetic_questions(seed: int, n: int = 200) -> list[str]:
    rng = random.Random(seed)
    return [" ".join(rng.choices(SYNTHETIC_WORDS, k=6)) for _ in range(n)]


def environment() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    pricing_doc = yaml.safe_load(args.pricing.read_text(encoding="utf-8"))
    model = args.model
    if args.corpus:
        docs = [
            {"doc_id": str(i), "text": t}
            for i, t in enumerate(load_jsonl(args.corpus, "text", args.corpus_limit))
        ]
    else:
        docs = [{"doc_id": str(i), "text": q} for i, q in enumerate(synthetic_questions(0, 500))]

    runs: list[dict[str, Any]] = []
    for repeat, seed in enumerate(args.seeds):
        if args.questions:
            questions = load_jsonl(args.questions, "question", 10_000)
        else:
            questions = synthetic_questions(seed)
        random.Random(seed).shuffle(questions)
        for cond in condition_order(repeat):
            tracing = make_tracing(cond, args.collector)
            runtime = build_runtime(tracing, docs, args.llm_delay_ms / 1000, pricing_doc, model)
            latencies, errors = await measure_over_http(
                runtime, questions, args.warmup, args.requests
            )
            tracing.shutdown()  # 남은 스팬을 내보내거나(on) 재시도 후 버린다(collector_down)
            row: dict[str, Any] = {
                "repeat": repeat,
                "seed": seed,
                "condition": cond,
                **summarize(latencies),
                "errors": errors,
            }
            if tracing.counter is not None:
                row["spans_exported"] = tracing.counter.exported
                row["spans_failed"] = tracing.counter.failed
            runs.append(row)
            print(json.dumps(row, ensure_ascii=False))

    return {
        "experiment": "sdk-overhead",
        "spec": "telemetry.md > 8, test-plan.md > 8.3-2",
        "config": {
            "requests": args.requests,
            "warmup": args.warmup,
            "seeds": args.seeds,
            "llm_delay_ms": args.llm_delay_ms,
            "concurrency": 1,
            "model": model,
            "corpus_docs": len(docs),
            "questions": str(args.questions.name) if args.questions else "synthetic",
            "collector": args.collector,
        },
        "environment": environment(),
        "summary": aggregate(runs),
        "runs": runs,
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="계측 오버헤드 p95 측정 (telemetry.md > 8)")
    p.add_argument("--collector", default="http://localhost:4319")
    p.add_argument("--requests", type=int, default=500)
    p.add_argument("--warmup", type=int, default=50)
    p.add_argument("--seeds", type=int, nargs="+", default=[42, 43, 44])
    p.add_argument("--llm-delay-ms", type=float, default=50.0)
    p.add_argument("--model", default="claude-haiku-4-5-20251001")
    p.add_argument("--pricing", type=Path, default=Path("../configs/pricing/anthropic-v1.yaml"))
    p.add_argument("--questions", type=Path)
    p.add_argument("--corpus", type=Path)
    p.add_argument("--corpus-limit", type=int, default=2000)
    p.add_argument("--out", type=Path)
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    report = asyncio.run(run(args))
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
