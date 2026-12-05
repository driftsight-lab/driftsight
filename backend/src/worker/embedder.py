"""응답 임베딩 구현체 — interfaces.md > 5.5 Embedder (all-MiniLM-L6-v2, 384차원, CPU).

- 모델 적재는 생성자에서 끝낸다. 리비전은 고정값만 쓴다(model-registry.md > 4)
- 벡터는 L2 정규화해서 돌려준다. 256 word piece를 넘는 응답은 모델이 앞부분만 쓴다(erd D-6)
"""

from collections.abc import Sequence
from typing import Any

import numpy as np

from src.interfaces.exceptions import DetectorInputError, EmbeddingError

MAX_BATCH = 64  # interfaces.md > 5.5 입력 제약


def model_label(repo: str, revision: str | None) -> str:
    """`embeddings.model_name` — `저장소@리비전`(model-registry.md > 4).

    같은 `model_name`끼리만 거리 비교가 유효하다(erd.md > embeddings 비고).
    """
    return f"{repo}@{revision}" if revision else repo


class SentenceTransformerEmbedder:
    def __init__(self, repo: str, revision: str | None, *, model: Any = None) -> None:
        """`model`은 테스트용 주입 지점. 없으면 sentence-transformers로 적재한다."""
        self._name = model_label(repo, revision)
        if model is None:
            try:
                from sentence_transformers import SentenceTransformer  # 무거운 import

                model = SentenceTransformer(repo, revision=revision, device="cpu")
            except Exception as exc:
                raise EmbeddingError(f"embedding model load failed: {self._name}") from exc
        self._model = model
        # sentence-transformers 6.x에서 이름이 바뀌었다(이전 이름은 FutureWarning)
        get_dim = getattr(model, "get_embedding_dimension", None)
        dim = get_dim() if get_dim else model.get_sentence_embedding_dimension()
        if dim is None:
            raise EmbeddingError(f"embedding dimension unknown: {self._name}")
        self._dimension = int(dim)

    @property
    def name(self) -> str:
        return self._name

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts or len(texts) > MAX_BATCH:
            raise DetectorInputError(f"embed_batch takes 1~{MAX_BATCH} texts, got {len(texts)}")
        if any(not t for t in texts):
            raise DetectorInputError("embed_batch text must not be empty")
        try:
            vectors = np.asarray(
                self._model.encode(list(texts), normalize_embeddings=True), dtype=np.float32
            )
        except Exception as exc:
            raise EmbeddingError(f"embedding inference failed: {exc}") from exc
        if vectors.shape != (len(texts), self._dimension):
            raise EmbeddingError(f"unexpected embedding shape {vectors.shape}")
        return [row.tolist() for row in vectors]


def check_dimension(embedder: SentenceTransformerEmbedder, expected: int) -> None:
    """DB `VECTOR(n)`과 모델 차원이 다르면 기동을 멈춘다(interfaces.md > 5.5 구현 노트)."""
    if embedder.dimension != expected:
        raise EmbeddingError(
            f"embedding dimension {embedder.dimension} != embeddings.vector({expected})"
        )
