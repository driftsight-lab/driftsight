import pytest

from src.evaluate.benchmark_onnx_cpu import chunks, measure, pick_samples, throughput
from tests.onnx_tiny import FakeTokenizer, write_tiny_model


def _rows(n):
    return [{"id": str(i), "prompt": "p", "answer": "a " * (i % 7 + 1)} for i in range(n)]


def test_pick_samples_is_seeded_and_ignores_input_order():
    rows = _rows(50)
    a = pick_samples(rows, 10, seed=42)
    b = pick_samples(list(reversed(rows)), 10, seed=42)
    assert [r["id"] for r in a] == [r["id"] for r in b]
    assert len({r["id"] for r in a}) == 10
    assert [r["id"] for r in pick_samples(rows, 10, seed=43)] != [r["id"] for r in a]
    with pytest.raises(ValueError):
        pick_samples(rows, 51, seed=42)


def test_chunks_and_throughput():
    assert [list(c) for c in chunks([1, 2, 3, 4, 5], 2)] == [[1, 2], [3, 4], [5]]
    assert throughput(500, 250_000) == 2.0


def test_measure_reports_latency_and_throughput(tmp_path):
    import onnxruntime as ort

    write_tiny_model(tmp_path / "model.onnx")
    session = ort.InferenceSession(str(tmp_path / "model.onnx"))
    result = measure(
        session, FakeTokenizer(), _rows(10), max_length=16, warmup=3, batch_sizes=[1, 4]
    )
    lat = result["latency_ms_batch1"]
    assert 0 <= lat["p50"] <= lat["p95"]  # 작은 모델은 0.1ms 아래라 0.0으로 반올림될 수 있다
    by_bs = {t["batch_size"]: t for t in result["throughput"]}
    assert by_bs[1]["batches"] == 10 and by_bs[4]["batches"] == 3
    assert all(t["responses_per_sec"] > 0 for t in result["throughput"])
