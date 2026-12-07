"""ONNX FP32 폴더를 동적 INT8로 양자화해 워커가 그대로 읽을 수 있는 폴더로 저장한다.

- 양자화: onnxruntime.quantization.quantize_dynamic (ADR-023, 설정은 --config의 quantize)
- 출력 폴더: model.onnx(INT8) + FP32 폴더의 config·토크나이저 파일 복사본.
  워커(backend/src/worker/detector.py)는 onnx_dir/model.onnx와 토크나이저를 읽는다.
- 보고서(--report, JSON): 양자화 설정, FP32·INT8 크기(MB·MiB), 파라미터 수, 라이브러리 버전.
  ONNX 파일은 Git에 올리지 않는다(model/CLAUDE.md > 3).

재현 명령 (model/ 에서, check_lettucedetect_onnx로 FP32 폴더를 만든 뒤):
    uv run python -m src.convert.quantize_onnx_int8 \
        --config configs/convert/a_onnx_int8.yaml \
        --fp32-dir ../models/lettucedetect-onnx \
        --int8-dir ../models/lettucedetect-onnx-int8 \
        --report ../models/lettucedetect-onnx-int8-quantize.json
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import shutil
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from src.convert.check_lettucedetect_onnx import onnx_size_mib

MODEL_FILE = "model.onnx"


def onnx_size_mb(onnx_dir: Path) -> float:
    """디스크 크기(MB, 10^6 바이트). protocol.md > 과제 A > 지표의 단위."""
    files = [p for p in onnx_dir.iterdir() if p.name.endswith((".onnx", ".onnx_data"))]
    if not files:
        raise FileNotFoundError(f"{onnx_dir}에 ONNX 파일이 없음")
    return round(sum(p.stat().st_size for p in files) / 10**6, 1)


def copy_support_files(src_dir: Path, dst_dir: Path) -> list[str]:
    """ONNX 가중치를 뺀 나머지 파일(config·토크나이저)을 복사한다. 복사한 파일 이름 목록."""
    copied = []
    for path in sorted(src_dir.iterdir()):
        if path.is_file() and not path.name.endswith((".onnx", ".onnx_data")):
            shutil.copy2(path, dst_dir / path.name)
            copied.append(path.name)
    return copied


def parameter_count(model_path: Path) -> int:
    """ONNX 그래프 initializer 원소 수 합. FP32 모델에서 세면 파라미터 수와 같다."""
    import onnx

    model = onnx.load(str(model_path), load_external_data=False)
    return sum(math.prod(t.dims) for t in model.graph.initializer)


def quantize(fp32_dir: Path, int8_dir: Path, settings: dict[str, Any]) -> list[str]:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    src = fp32_dir / MODEL_FILE
    if not src.exists():
        raise FileNotFoundError(f"{src}가 없음. check_lettucedetect_onnx로 FP32 폴더를 먼저 만든다")
    int8_dir.mkdir(parents=True, exist_ok=True)
    quantize_dynamic(
        src,
        int8_dir / MODEL_FILE,
        op_types_to_quantize=settings["op_types_to_quantize"],
        per_channel=settings["per_channel"],
        reduce_range=settings["reduce_range"],
        weight_type=QuantType[settings["weight_type"]],
    )
    return copy_support_files(fp32_dir, int8_dir)


def build_report(
    fp32_dir: Path, int8_dir: Path, settings: dict[str, Any], copied: list[str]
) -> dict[str, Any]:
    import onnxruntime

    fp32_mb, int8_mb = onnx_size_mb(fp32_dir), onnx_size_mb(int8_dir)
    return {
        "quantize": {"method": "onnxruntime.quantization.quantize_dynamic", **settings},
        "copied_files": copied,
        "parameters": parameter_count(fp32_dir / MODEL_FILE),
        "size": {
            "fp32_mb": fp32_mb,
            "int8_mb": int8_mb,
            "fp32_mib": onnx_size_mib(fp32_dir),
            "int8_mib": onnx_size_mib(int8_dir),
            "int8_over_fp32": round(int8_mb / fp32_mb, 3),
        },
        "versions": {"onnx": version("onnx"), "onnxruntime": onnxruntime.__version__},
        "machine": {"platform": platform.platform(), "processor": platform.processor()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--fp32-dir", type=Path, required=True)
    parser.add_argument("--int8-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    settings = yaml.safe_load(args.config.read_text(encoding="utf-8"))["quantize"]
    copied = quantize(args.fp32_dir, args.int8_dir, settings)
    report = build_report(args.fp32_dir, args.int8_dir, settings, copied)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
