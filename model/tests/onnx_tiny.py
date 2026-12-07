"""테스트용 작은 ONNX 토큰 분류 모델: input_ids → Gather(임베딩) → MatMul → logits[B, S, 2]."""

from __future__ import annotations

from pathlib import Path

import numpy as np

VOCAB, HIDDEN, LABELS = 1000, 64, 2


def write_tiny_model(path: Path) -> int:
    """모델을 저장하고 파라미터 수를 돌려준다."""
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    rng = np.random.default_rng(0)
    emb = rng.normal(size=(VOCAB, HIDDEN)).astype(np.float32)
    proj = rng.normal(size=(HIDDEN, LABELS)).astype(np.float32)
    graph = helper.make_graph(
        [
            helper.make_node("Gather", ["emb", "input_ids"], ["hidden"]),
            helper.make_node("MatMul", ["hidden", "proj"], ["logits"]),
        ],
        "tiny",
        [helper.make_tensor_value_info("input_ids", TensorProto.INT64, ["batch", "seq"])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, ["batch", "seq", LABELS])],
        initializer=[numpy_helper.from_array(emb, "emb"), numpy_helper.from_array(proj, "proj")],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.save(model, str(path))
    return emb.size + proj.size


class FakeTokenizer:
    """답변 단어 수만큼 토큰을 만드는 토크나이저. padding=True면 배치 안 최장 길이로 맞춘다."""

    def __call__(self, prompts, answers, *, truncation, max_length, padding, return_tensors):
        lengths = [min(max_length, 1 + len(a.split())) for a in answers]
        width = max(lengths)
        ids = np.zeros((len(answers), width), dtype=np.int64)
        mask = np.zeros_like(ids)
        for i, n in enumerate(lengths):
            ids[i, :n] = np.arange(1, n + 1) % VOCAB
            mask[i, :n] = 1
        return {"input_ids": ids, "attention_mask": mask}
