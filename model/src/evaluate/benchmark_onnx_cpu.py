"""ONNX 폴더 하나의 CPU 지연(배치 1 p50/p95)과 처리량(배치 크기별)을 잰다 — 과제 A 효율 지표.

측정 조건 (configs/convert/a_onnx_int8.yaml > benchmark, protocol.md > 과제 A > 지표):
- 입력: RAGTruth test를 id 순으로 정렬한 뒤 시드로 고른 같은 N건. FP32·INT8에 같은 입력이 들어간다.
- 세션: onnxruntime.InferenceSession(CPUExecutionProvider), intra_op_num_threads 고정.
  워커(backend/src/worker/detector.py)처럼 model.onnx를 직접 읽는다.
- 토큰화: tokenizer(prompt, answer, truncation="only_first", max_length). 측정 전에 미리 끝내고,
  시간은 session.run만 잰다.
- 지연: 예열 W회 뒤 배치 1로 N회. 배치 1 처리량은 이 N회의 합계 시간으로 계산한다.
- 배치 B(>1) 처리량: 같은 N건을 순서대로 B개씩 묶어(padding=True, 배치 안 최장 길이) 한 번씩 돌린다.
  예열은 앞쪽 ceil(W/B)개 배치.
서버(Vultr)가 아닌 PC에서 잰 값은 "로컬 참고값"이다(protocol.md > 0.4). 다른 무거운 작업과 함께 돌리지 않는다.

재현 명령 (model/ 에서, FP32·INT8 각각 한 번씩):
    uv run python -m src.evaluate.benchmark_onnx_cpu \
        --config configs/convert/a_onnx_int8.yaml \
        --model-config configs/models/lettucedetect.yaml \
        --test-file src/data/processed/ragtruth/test.jsonl \
        --onnx-dir ../models/lettucedetect-onnx --format onnx-fp32 \
        --out ../models/benchmark-onnx-fp32.json
    (INT8은 --onnx-dir ../models/lettucedetect-onnx-int8 --format onnx-int8
     --out ../models/benchmark-onnx-int8.json)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import time
from collections.abc import Sequence
from pathlib import Path
from statistics import mean, median
from typing import Any

import numpy as np
import yaml

from src.convert.check_lettucedetect_onnx import _p95
from src.data.preprocess_ragtruth import read_jsonl

Feed = dict[str, np.ndarray]


def pick_samples(rows: list[dict[str, Any]], n: int, seed: int) -> list[dict[str, Any]]:
    """id 순으로 정렬한 뒤 시드로 n건을 비복원 추출한다. 같은 시드면 FP32·INT8이 같은 입력을 쓴다."""
    ordered = sorted(rows, key=lambda r: int(r["id"]))
    if n > len(ordered):
        raise ValueError(f"표본 {n}건이 전체 {len(ordered)}건보다 많다")
    idx = np.random.default_rng(seed).choice(len(ordered), size=n, replace=False)
    return [ordered[i] for i in idx]


def chunks(items: Sequence[Any], size: int) -> list[Sequence[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def encode(
    tokenizer: Any, rows: Sequence[dict[str, Any]], max_length: int, input_names: set[str]
) -> Feed:
    enc = tokenizer(
        [r["prompt"] for r in rows],
        [r["answer"] for r in rows],
        truncation="only_first",
        max_length=max_length,
        padding=True,
        return_tensors="np",
    )
    return {k: np.asarray(v, dtype=np.int64) for k, v in enc.items() if k in input_names}


def timed_runs(session: Any, feeds: Sequence[Feed]) -> list[float]:
    """feed마다 session.run 한 번의 경과 시간(ms)."""
    elapsed = []
    for feed in feeds:
        start = time.perf_counter()
        session.run(None, feed)
        elapsed.append((time.perf_counter() - start) * 1000)
    return elapsed


def latency_summary(latencies_ms: Sequence[float]) -> dict[str, float]:
    return {
        "p50": round(median(latencies_ms), 1),
        "p95": round(_p95(list(latencies_ms)), 1),
        "mean": round(mean(latencies_ms), 1),
    }


def throughput(n_responses: int, total_ms: float) -> float:
    """초당 처리 응답 수."""
    return round(n_responses / (total_ms / 1000), 3)


def measure(
    session: Any,
    tokenizer: Any,
    rows: list[dict[str, Any]],
    max_length: int,
    warmup: int,
    batch_sizes: Sequence[int],
) -> dict[str, Any]:
    input_names = {i.name for i in session.get_inputs()}

    singles = [encode(tokenizer, [r], max_length, input_names) for r in rows]
    timed_runs(session, [singles[i % len(singles)] for i in range(warmup)])
    latencies = timed_runs(session, singles)
    results: dict[str, Any] = {
        "latency_ms_batch1": latency_summary(latencies),
        "throughput": [],
    }

    for bs in batch_sizes:
        if bs == 1:
            total_ms, n_batches = sum(latencies), len(rows)
        else:
            batches = [encode(tokenizer, b, max_length, input_names) for b in chunks(rows, bs)]
            timed_runs(session, batches[: math.ceil(warmup / bs)])
            total_ms, n_batches = sum(timed_runs(session, batches)), len(batches)
        results["throughput"].append(
            {
                "batch_size": bs,
                "batches": n_batches,
                "total_sec": round(total_ms / 1000, 2),
                "responses_per_sec": throughput(len(rows), total_ms),
            }
        )
    return results


def run(
    onnx_dir: Path,
    serving_format: str,
    rows: list[dict[str, Any]],
    bench: dict[str, Any],
    max_length: int,
) -> dict[str, Any]:
    import onnxruntime as ort
    import transformers
    from transformers import AutoTokenizer

    options = ort.SessionOptions()
    options.intra_op_num_threads = bench["intra_op_num_threads"]
    session = ort.InferenceSession(
        str(onnx_dir / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )
    tokenizer = AutoTokenizer.from_pretrained(str(onnx_dir))
    started = time.perf_counter()
    measured = measure(session, tokenizer, rows, max_length, bench["warmup"], bench["batch_sizes"])
    return {
        "format": serving_format,
        "onnx_dir": onnx_dir.name,
        "reference": "로컬 참고값 (Vultr vhp-4c-8gb 아님)",
        "timed_span": "session.run만 (토큰화 제외)",
        "samples": len(rows),
        "sample_ids": [str(r["id"]) for r in rows],
        "seed": bench["seed"],
        "warmup": bench["warmup"],
        "intra_op_num_threads": bench["intra_op_num_threads"],
        "max_length": max_length,
        **measured,
        "wall_sec": round(time.perf_counter() - started, 1),
        "versions": {"onnxruntime": ort.__version__, "transformers": transformers.__version__},
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--model-config", type=Path, required=True)
    parser.add_argument("--test-file", type=Path, required=True)
    parser.add_argument("--onnx-dir", type=Path, required=True)
    parser.add_argument("--format", required=True, help="예: onnx-fp32, onnx-int8")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    bench = yaml.safe_load(args.config.read_text(encoding="utf-8"))["benchmark"]
    max_length = yaml.safe_load(args.model_config.read_text(encoding="utf-8"))["max_length"]
    rows = pick_samples(read_jsonl(args.test_file), bench["samples"], bench["seed"])
    report = run(args.onnx_dir, args.format, rows, bench, max_length)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    summary = {k: report[k] for k in ("format", "latency_ms_batch1", "throughput", "wall_sec")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
