"""ONNX FP32 대비 INT8의 응답 단위 F1 하락폭·크기·CPU 효율을 모아 과제 A 결과 폴더를 만든다.

입력 (모두 저장소 루트 models/ 아래, Git 제외):
- score_ragtruth 점수 파일 2개 (FP32·INT8, RAGTruth test 같은 id 집합)
- quantize_onnx_int8 보고서 (크기·파라미터 수·양자화 설정)
- benchmark_onnx_cpu 보고서 2개 (FP32·INT8, 같은 표본)

지표 (protocol.md > 과제 A > 지표):
- 응답 단위 F1: 답변 토큰 중 argmax가 환각인 토큰이 하나라도 있으면 양성(pred_hallucinated), micro
- F1 하락폭: INT8 F1 − FP32 F1. 같은 응답을 다시 뽑는 대응 부트스트랩으로 신뢰구간을 낸다(0.4)
- 1단계 단독 τ별 F1·2단계 호출 비율(r=0): score >= τ 기준, τ는 configs/routing/b2_ragtruth.yaml
- 지연·처리량: 로컬 참고값
토큰 단위 F1은 점수 파일에 구간이 없어 이번에는 계산하지 않는다.

출력 (--results-dir): metrics.json, config.yaml(실제 실행 설정 사본), env.txt(패키지·git·하드웨어).
--md-out을 주면 PR 본문용 표를 markdown으로 저장한다.

재현 명령 (model/ 에서, 양자화·채점·지연 측정 후):
    uv run python -m src.evaluate.compare_onnx_int8 \
        --config configs/convert/a_onnx_int8.yaml \
        --model-config configs/models/lettucedetect.yaml \
        --routing-config configs/routing/b2_ragtruth.yaml \
        --fp32-scores ../models/stage1-scores-ragtruth-test.jsonl \
        --int8-scores ../models/stage1-scores-ragtruth-test-int8.jsonl \
        --quantize-report ../models/lettucedetect-onnx-int8-quantize.json \
        --fp32-bench ../models/benchmark-onnx-fp32.json \
        --int8-bench ../models/benchmark-onnx-int8.json \
        --results-dir ../docs/experiments/results/A/20261206-lettucedetect-onnx-int8-s42 \
        --md-out ../models/compare-onnx-int8.md
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
from collections.abc import Sequence
from importlib.metadata import distributions
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from src.data.preprocess_ragtruth import read_jsonl
from src.evaluate.metrics import PRF, _prf

LOCAL_REFERENCE = "로컬 참고값 (Vultr vhp-4c-8gb 아님, protocol.md > 0.4)"
INPUT_FILES = ("fp32-scores", "int8-scores", "quantize-report", "fp32-bench", "int8-bench")


def align(
    fp32_rows: list[dict[str, Any]], int8_rows: list[dict[str, Any]]
) -> dict[str, np.ndarray]:
    """두 점수 파일을 id로 맞춘다. id 집합이나 정답 라벨이 다르면 비교하지 않는다."""
    fp32 = {str(r["id"]): r for r in fp32_rows}
    int8 = {str(r["id"]): r for r in int8_rows}
    if len(fp32) != len(fp32_rows) or len(int8) != len(int8_rows):
        raise ValueError("점수 파일에 중복 id가 있다")
    if fp32.keys() != int8.keys():
        missing = len(fp32.keys() ^ int8.keys())
        raise ValueError(f"FP32·INT8 점수 파일의 id 집합이 다르다 (차이 {missing}건)")
    ids = sorted(fp32, key=int)
    gold = np.array([bool(fp32[i]["gold_hallucinated"]) for i in ids])
    if (gold != np.array([bool(int8[i]["gold_hallucinated"]) for i in ids])).any():
        raise ValueError("FP32·INT8 점수 파일의 정답 라벨이 다르다")
    return {
        "gold": gold,
        "fp32_pred": np.array([bool(fp32[i]["pred_hallucinated"]) for i in ids]),
        "int8_pred": np.array([bool(int8[i]["pred_hallucinated"]) for i in ids]),
        "fp32_score": np.array([float(fp32[i]["score"]) for i in ids]),
        "int8_score": np.array([float(int8[i]["score"]) for i in ids]),
    }


def response_prf(gold: np.ndarray, pred: np.ndarray) -> PRF:
    return _prf(int((gold & pred).sum()), int((~gold & pred).sum()), int((gold & ~pred).sum()))


def _f1_rows(gold: np.ndarray, pred: np.ndarray) -> np.ndarray:
    """2차원(반복 × 응답) 배열의 행마다 F1 = 2tp / (2tp + fp + fn). 분모 0이면 0."""
    tp = (gold & pred).sum(axis=1)
    denom = 2 * tp + (~gold & pred).sum(axis=1) + (gold & ~pred).sum(axis=1)
    return np.divide(2 * tp, denom, out=np.zeros(len(tp)), where=denom > 0)


def bootstrap_f1_drop(
    gold: np.ndarray,
    before: np.ndarray,
    after: np.ndarray,
    iterations: int,
    confidence: float,
    seed: int,
) -> dict[str, float]:
    """F1(after) − F1(before)의 대응 부트스트랩 신뢰구간. 같은 응답 표본에서 두 F1을 함께 잰다."""
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(gold), size=(iterations, len(gold)))
    diff = _f1_rows(gold[idx], after[idx]) - _f1_rows(gold[idx], before[idx])
    alpha = (1 - confidence) / 2
    return {
        "low": round(float(np.quantile(diff, alpha)), 4),
        "high": round(float(np.quantile(diff, 1 - alpha)), 4),
    }


def agreement(data: dict[str, np.ndarray]) -> dict[str, Any]:
    a, b = data["fp32_pred"], data["int8_pred"]
    score_diff = np.abs(data["int8_score"] - data["fp32_score"])
    return {
        "same_prediction": int((a == b).sum()),
        "fp32_clean_to_int8_hallucinated": int((~a & b).sum()),
        "fp32_hallucinated_to_int8_clean": int((a & ~b).sum()),
        "score_abs_diff_mean": round(float(score_diff.mean()), 6),
        "score_abs_diff_max": round(float(score_diff.max()), 6),
    }


def routing_table(data: dict[str, np.ndarray], taus: Sequence[float]) -> list[dict[str, Any]]:
    """τ별 1단계 단독(score >= τ) F1과 2단계 호출 비율(r=0)."""
    table = []
    gold = data["gold"]
    for tau in taus:
        row: dict[str, Any] = {"tau": tau}
        for fmt in ("fp32", "int8"):
            routed = data[f"{fmt}_score"] >= tau
            row[f"{fmt}_f1"] = round(response_prf(gold, routed).f1, 4)
            row[f"{fmt}_stage2_rate"] = round(float(routed.mean()), 4)
        row["f1_drop"] = round(row["int8_f1"] - row["fp32_f1"], 4)
        table.append(row)
    return table


def _bench_entry(bench: dict[str, Any]) -> dict[str, Any]:
    return {k: bench[k] for k in ("latency_ms_batch1", "throughput", "intra_op_num_threads")}


def build_metrics(
    data: dict[str, np.ndarray],
    f1_cfg: dict[str, Any],
    taus: Sequence[float],
    model_cfg: dict[str, Any],
    quantize_report: dict[str, Any],
    fp32_bench: dict[str, Any],
    int8_bench: dict[str, Any],
) -> dict[str, Any]:
    if fp32_bench["sample_ids"] != int8_bench["sample_ids"]:
        raise ValueError("FP32·INT8 지연 측정의 표본이 다르다. 같은 config로 다시 잰다")
    gold = data["gold"]
    fp32 = response_prf(gold, data["fp32_pred"])
    int8 = response_prf(gold, data["int8_pred"])
    ci = bootstrap_f1_drop(
        gold,
        data["fp32_pred"],
        data["int8_pred"],
        f1_cfg["bootstrap_iterations"],
        f1_cfg["confidence"],
        f1_cfg["seed"],
    )
    return {
        "experiment": "lettucedetect-onnx-int8",
        "spec": "docs/experiments/protocol.md > 과제 A",
        "model": {k: model_cfg[k] for k in ("repo", "revision", "max_length")},
        "dataset": {"name": "RAGTruth test", "n": len(gold), "n_hallucinated": int(gold.sum())},
        "quantize": quantize_report["quantize"],
        "size": {"parameters": quantize_report["parameters"], **quantize_report["size"]},
        "response_level": {
            "definition": "응답에 argmax 환각 토큰이 하나라도 있으면 양성, micro",
            "onnx_fp32": fp32.to_dict(),
            "onnx_int8": int8.to_dict(),
            "f1_drop": round(int8.f1 - fp32.f1, 4),
            "f1_drop_ci": {
                **ci,
                "confidence": f1_cfg["confidence"],
                "method": "paired bootstrap",
                "iterations": f1_cfg["bootstrap_iterations"],
                "seed": f1_cfg["seed"],
            },
        },
        "agreement": agreement(data),
        "stage1_only_by_tau": routing_table(data, taus),
        "efficiency": {
            "reference": LOCAL_REFERENCE,
            "timed_span": fp32_bench["timed_span"],
            "samples": fp32_bench["samples"],
            "seed": fp32_bench["seed"],
            "warmup": fp32_bench["warmup"],
            "sample_ids": fp32_bench["sample_ids"],
            "onnx_fp32": _bench_entry(fp32_bench),
            "onnx_int8": _bench_entry(int8_bench),
        },
        "machine": int8_bench["machine"],
        "not_measured": ["token_level_f1", "char_level_f1"],
    }


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def env_text(machine: dict[str, Any], command: str) -> str:
    packages = sorted(
        f"{d.metadata['Name']}=={d.version}" for d in distributions() if d.metadata["Name"]
    )
    lines = [
        f"git_commit: {_git_commit()}",
        (
            f"host: {machine['platform']}, {machine['processor']} "
            f"({os.cpu_count()} logical CPU), Python {platform.python_version()}"
        ),
        f"environment: local PC — {LOCAL_REFERENCE}",
        f"command: {command}",
        "packages:",
        *packages,
    ]
    return "\n".join(lines) + "\n"


def to_markdown(metrics: dict[str, Any]) -> str:
    rl, size, eff = metrics["response_level"], metrics["size"], metrics["efficiency"]
    fp32_b, int8_b = eff["onnx_fp32"], eff["onnx_int8"]
    ci = rl["f1_drop_ci"]

    def tput(bench: dict[str, Any], bs: int) -> str:
        found = [t["responses_per_sec"] for t in bench["throughput"] if t["batch_size"] == bs]
        return f"{found[0]:.2f}" if found else "-"

    batch_sizes = [t["batch_size"] for t in fp32_b["throughput"]]
    lines = [
        f"RAGTruth test {metrics['dataset']['n']}건 (환각 {metrics['dataset']['n_hallucinated']}건)",
        "",
        "| 지표 | ONNX FP32 | ONNX INT8 | 차이 |",
        "| --- | --- | --- | --- |",
        (
            f"| 응답 단위 F1 | {rl['onnx_fp32']['f1']:.4f} | {rl['onnx_int8']['f1']:.4f} "
            f"| {rl['f1_drop']:+.4f} ({ci['confidence']:.0%} CI {ci['low']:+.4f} ~ "
            f"{ci['high']:+.4f}) |"
        ),
        (
            f"| 응답 단위 P / R | {rl['onnx_fp32']['precision']:.4f} / "
            f"{rl['onnx_fp32']['recall']:.4f} | {rl['onnx_int8']['precision']:.4f} / "
            f"{rl['onnx_int8']['recall']:.4f} | |"
        ),
        (
            f"| 크기 MB (MiB) | {size['fp32_mb']} ({size['fp32_mib']}) "
            f"| {size['int8_mb']} ({size['int8_mib']}) | ×{size['int8_over_fp32']} |"
        ),
        (
            f"| CPU 지연 p50 / p95 ms, 배치 1 (로컬 참고값) "
            f"| {fp32_b['latency_ms_batch1']['p50']} / {fp32_b['latency_ms_batch1']['p95']} "
            f"| {int8_b['latency_ms_batch1']['p50']} / {int8_b['latency_ms_batch1']['p95']} | |"
        ),
        *(
            f"| 처리량 응답/초, 배치 {bs} (로컬 참고값) | {tput(fp32_b, bs)} | {tput(int8_b, bs)} | |"
            for bs in batch_sizes
        ),
        "",
        (
            f"지연·처리량: {eff['reference']}, 표본 {eff['samples']}건(시드 {eff['seed']}), "
            f"예열 {eff['warmup']}회, intra_op_num_threads={fp32_b['intra_op_num_threads']}, "
            f"{eff['timed_span']}"
        ),
        "",
        "| τ | FP32 F1 | INT8 F1 | F1 차이 | FP32 2단계 호출 비율 | INT8 2단계 호출 비율 |",
        "| --- | --- | --- | --- | --- | --- |",
        *(
            f"| {r['tau']} | {r['fp32_f1']:.4f} | {r['int8_f1']:.4f} | {r['f1_drop']:+.4f} "
            f"| {r['fp32_stage2_rate']:.1%} | {r['int8_stage2_rate']:.1%} |"
            for r in metrics["stage1_only_by_tau"]
        ),
    ]
    return "\n".join(lines)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "model-config", "routing-config"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in INPUT_FILES:
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    config = _load_yaml(args.config)
    model_cfg = _load_yaml(args.model_config)
    taus = _load_yaml(args.routing_config)["grid"]["tau"]
    data = align(read_jsonl(args.fp32_scores), read_jsonl(args.int8_scores))
    metrics = build_metrics(
        data,
        config["f1"],
        taus,
        model_cfg,
        _load_json(args.quantize_report),
        _load_json(args.fp32_bench),
        _load_json(args.int8_bench),
    )

    args.results_dir.mkdir(parents=True, exist_ok=True)
    (args.results_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    run_config = {
        "experiment": metrics["experiment"],
        "model": metrics["model"],
        **config,
        "routing_tau": taus,
        "inputs": {name: Path(getattr(args, name.replace("-", "_"))).name for name in INPUT_FILES},
    }
    (args.results_dir / "config.yaml").write_text(
        yaml.safe_dump(run_config, allow_unicode=True, sort_keys=False), "utf-8"
    )
    command = "uv run python -m src.evaluate.compare_onnx_int8 " + " ".join(sys.argv[1:])
    (args.results_dir / "env.txt").write_text(env_text(metrics["machine"], command), "utf-8")

    markdown = to_markdown(metrics)
    if args.md_out:
        args.md_out.write_text(markdown + "\n", "utf-8")
    print(markdown)
    print(f"\n저장: {args.results_dir}")


if __name__ == "__main__":
    main()
