"""임베딩 구현체·단계 — interfaces.md > 5.5, policies.md > 6.2 (임베딩 실패 격리)."""

from collections.abc import Sequence

import numpy as np
import pytest

from src.interfaces.exceptions import DetectorInputError, EmbeddingError
from src.worker.embedder import SentenceTransformerEmbedder, check_dimension, model_label
from src.worker.embedding import embed_answers

REPO, REV = "sentence-transformers/all-MiniLM-L6-v2", "1110a243"


class FakeModel:
    """sentence-transformers 대역 — 텍스트 길이로 방향이 다른 벡터를 만든다."""

    def __init__(self, dim: int = 384, broken: bool = False) -> None:
        self.dim, self.broken = dim, broken

    def get_sentence_embedding_dimension(self) -> int:
        return self.dim

    def encode(self, texts: list[str], normalize_embeddings: bool) -> np.ndarray:
        if self.broken:
            raise RuntimeError("onnx crashed")
        vectors = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            vectors[i, len(text) % self.dim] = 1.0
        return vectors


def _embedder(**kw: object) -> SentenceTransformerEmbedder:
    return SentenceTransformerEmbedder(REPO, REV, model=FakeModel(**kw))  # type: ignore[arg-type]


def test_name_and_dimension() -> None:
    embedder = _embedder()
    assert embedder.name == f"{REPO}@{REV}" == model_label(REPO, REV)
    assert embedder.dimension == 384


def test_keeps_order_and_unit_norm() -> None:
    vectors = _embedder().embed_batch(["a", "bb", "ccc"])

    assert [int(np.argmax(v)) for v in vectors] == [1, 2, 3]
    assert all(len(v) == 384 and np.linalg.norm(v) == pytest.approx(1.0) for v in vectors)


@pytest.mark.parametrize("texts", [[], ["x"] * 65, ["ok", ""]])
def test_rejects_bad_input(texts: list[str]) -> None:
    with pytest.raises(DetectorInputError):
        _embedder().embed_batch(texts)


def test_wraps_inference_error() -> None:
    with pytest.raises(EmbeddingError):
        _embedder(broken=True).embed_batch(["a"])


def test_dimension_must_match_db_vector() -> None:
    check_dimension(_embedder(), 384)
    with pytest.raises(EmbeddingError):
        check_dimension(_embedder(dim=768), 384)


def test_embed_answers_maps_trace_pk_and_skips_empty() -> None:
    rows = embed_answers(_embedder(), [(10, "a"), (11, ""), (12, "ccc")])

    assert [(r.trace_pk, int(np.argmax(r.vector)), r.model_name) for r in rows] == [
        (10, 1, f"{REPO}@{REV}"),
        (12, 3, f"{REPO}@{REV}"),
    ]


def test_embed_answers_isolates_failure() -> None:
    assert embed_answers(_embedder(broken=True), [(1, "a")]) == []


class _Embedder:
    name = "x"
    dimension = 384

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        raise AssertionError("must not be called")


def test_embed_answers_without_text_does_not_call_model() -> None:
    assert embed_answers(_Embedder(), [(1, "")]) == []
