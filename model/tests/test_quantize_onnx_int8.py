import numpy as np
import pytest

from src.convert.quantize_onnx_int8 import (
    build_report,
    copy_support_files,
    onnx_size_mb,
    quantize,
)
from tests.onnx_tiny import write_tiny_model

DEFAULTS = {
    "weight_type": "QInt8",
    "per_channel": False,
    "reduce_range": False,
    "op_types_to_quantize": None,
}


def _fp32_dir(tmp_path):
    fp32 = tmp_path / "fp32"
    fp32.mkdir()
    params = write_tiny_model(fp32 / "model.onnx")
    (fp32 / "config.json").write_text("{}")
    (fp32 / "tokenizer.json").write_text("{}")
    return fp32, params


def test_onnx_size_mb_uses_decimal_megabytes(tmp_path):
    (tmp_path / "model.onnx").write_bytes(b"0" * 2_000_000)
    (tmp_path / "tokenizer.json").write_bytes(b"0" * 5_000_000)  # ONNX 파일이 아니면 세지 않는다
    assert onnx_size_mb(tmp_path) == 2.0
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError):
        onnx_size_mb(tmp_path / "empty")


def test_copy_support_files_skips_onnx_weights(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    for name in ("model.onnx", "model.onnx_data", "config.json", "tokenizer.json"):
        (src / name).write_text("x")
    assert copy_support_files(src, dst) == ["config.json", "tokenizer.json"]
    assert sorted(p.name for p in dst.iterdir()) == ["config.json", "tokenizer.json"]


def test_quantize_writes_worker_loadable_folder(tmp_path):
    import onnxruntime as ort

    fp32, params = _fp32_dir(tmp_path)
    int8 = tmp_path / "int8"
    copied = quantize(fp32, int8, DEFAULTS)

    assert copied == ["config.json", "tokenizer.json"]
    assert (int8 / "model.onnx").exists()  # 워커는 onnx_dir/model.onnx를 읽는다
    feed = {"input_ids": np.array([[1, 2, 3, 4]], dtype=np.int64)}
    before = ort.InferenceSession(str(fp32 / "model.onnx")).run(None, feed)[0]
    after = ort.InferenceSession(str(int8 / "model.onnx")).run(None, feed)[0]
    assert after.shape == before.shape == (1, 4, 2)
    assert np.abs(after - before).max() < 0.5  # 양자화 오차는 있지만 같은 모델이다

    report = build_report(fp32, int8, DEFAULTS, copied)
    assert report["parameters"] == params
    assert report["size"]["int8_mb"] < report["size"]["fp32_mb"]
    assert report["quantize"]["method"] == "onnxruntime.quantization.quantize_dynamic"


def test_quantize_requires_fp32_model(tmp_path):
    with pytest.raises(FileNotFoundError):
        quantize(tmp_path, tmp_path / "int8", DEFAULTS)
