import numpy as np
import pytest

from src.evaluate.compare_onnx_int8 import (
    _f1_rows,
    align,
    bootstrap_f1_drop,
    build_metrics,
    env_text,
    response_prf,
    routing_table,
    to_markdown,
)
from src.evaluate.metrics import _prf


def _row(i, score, gold):
    return {
        "id": str(i),
        "score": score,
        "pred_hallucinated": score >= 0.5,
        "gold_hallucinated": gold,
    }


FP32 = [_row(10, 0.9, True), _row(2, 0.6, False), _row(3, 0.2, True), _row(4, 0.1, False)]
INT8 = [_row(4, 0.1, False), _row(3, 0.7, True), _row(2, 0.4, False), _row(10, 0.8, True)]


def test_align_sorts_by_numeric_id():
    data = align(FP32, INT8)
    assert data["gold"].tolist() == [False, True, False, True]  # id 2, 3, 4, 10
    assert data["fp32_pred"].tolist() == [True, False, False, True]
    assert data["int8_pred"].tolist() == [False, True, False, True]


def test_align_rejects_mismatched_inputs():
    with pytest.raises(ValueError, match="id 집합"):
        align(FP32, INT8[:3])
    with pytest.raises(ValueError, match="정답 라벨"):
        align(FP32, [*INT8[:3], _row(10, 0.8, False)])
    with pytest.raises(ValueError, match="중복"):
        align(FP32, [*INT8, INT8[0]])


def test_response_prf_and_f1_rows_match_metrics_prf():
    data = align(FP32, INT8)
    fp32 = response_prf(data["gold"], data["fp32_pred"])
    assert fp32 == _prf(1, 1, 1)
    rows = _f1_rows(data["gold"][None, :], data["fp32_pred"][None, :])
    assert rows[0] == pytest.approx(fp32.f1)
    assert _f1_rows(np.zeros((1, 3), bool), np.zeros((1, 3), bool))[0] == 0.0


def test_bootstrap_is_zero_for_identical_predictions_and_seeded():
    rng = np.random.default_rng(0)
    gold, pred = rng.random(300) < 0.3, rng.random(300) < 0.3
    assert bootstrap_f1_drop(gold, pred, pred, 200, 0.95, 42) == {"low": 0.0, "high": 0.0}
    other = pred.copy()
    other[:30] = ~other[:30]
    a = bootstrap_f1_drop(gold, pred, other, 200, 0.95, 42)
    assert a == bootstrap_f1_drop(gold, pred, other, 200, 0.95, 42)
    assert a["low"] <= a["high"]


def test_routing_table_uses_score_threshold():
    table = routing_table(align(FP32, INT8), [0.5])
    assert table[0]["fp32_stage2_rate"] == 0.5 and table[0]["int8_stage2_rate"] == 0.5
    assert table[0]["fp32_f1"] == 0.5 and table[0]["int8_f1"] == 1.0
    assert table[0]["f1_drop"] == 0.5


def _bench(ids):
    return {
        "timed_span": "session.run만 (토큰화 제외)",
        "samples": len(ids),
        "seed": 42,
        "warmup": 50,
        "sample_ids": ids,
        "intra_op_num_threads": 4,
        "latency_ms_batch1": {"p50": 10.0, "p95": 20.0, "mean": 12.0},
        "throughput": [
            {"batch_size": 1, "batches": 2, "total_sec": 1.0, "responses_per_sec": 2.0},
            {"batch_size": 8, "batches": 1, "total_sec": 0.5, "responses_per_sec": 4.0},
        ],
        "machine": {"platform": "test", "processor": "cpu", "cpu_count": 4},
    }


QUANT = {
    "quantize": {"method": "quantize_dynamic", "weight_type": "QInt8"},
    "parameters": 100,
    "size": {
        "fp32_mb": 600.0,
        "int8_mb": 150.0,
        "fp32_mib": 572.2,
        "int8_mib": 143.1,
        "int8_over_fp32": 0.25,
    },
}
MODEL = {"repo": "a/b", "revision": "0" * 40, "max_length": 4096, "check": {}}
F1 = {"bootstrap_iterations": 100, "confidence": 0.95, "seed": 42}


def test_build_metrics_and_markdown():
    data = align(FP32, INT8)
    metrics = build_metrics(data, F1, [0.5], MODEL, QUANT, _bench(["1", "2"]), _bench(["1", "2"]))
    rl = metrics["response_level"]
    assert rl["f1_drop"] == round(rl["onnx_int8"]["f1"] - rl["onnx_fp32"]["f1"], 4)
    assert metrics["model"] == {"repo": "a/b", "revision": "0" * 40, "max_length": 4096}
    assert metrics["agreement"]["same_prediction"] == 2
    md = to_markdown(metrics)
    assert "응답 단위 F1" in md and "로컬 참고값" in md and "| 0.5 |" in md


def test_build_metrics_rejects_different_benchmark_samples():
    with pytest.raises(ValueError, match="표본"):
        build_metrics(align(FP32, INT8), F1, [0.5], MODEL, QUANT, _bench(["1"]), _bench(["2"]))


def test_env_text_lists_commit_and_packages():
    text = env_text({"platform": "p", "processor": "c"}, "uv run x")
    assert text.startswith("git_commit: ")
    assert "command: uv run x" in text and "numpy==" in text
