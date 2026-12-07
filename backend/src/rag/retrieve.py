"""코퍼스 검색 — `rag.retrieve` 스팬 (telemetry.md > 3.3).

운영 검색은 `corpus_chunks`(pgvector, erd.md > 5.7)의 HNSW 코사인 검색이다. 적재는
`src.rag.index_corpus` 명령이 하고, 요청 경로에서는 읽기만 한다.
"""

import hashlib
import json
import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from opentelemetry import trace
from opentelemetry.trace import Tracer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.sdk import attributes as A
from src.sdk.attributes import contexts_attributes, sanitize
from src.shared.models import CorpusChunk

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievalConfig:
    """버전 관리 대상 검색 설정 (kind=retrieval)."""

    top_k: int
    chunk_size: int
    chunk_overlap: int = 0
    # 주입 실험 전용(SCN-005): 검색 결과에서 고정 선택한 문서를 이 비율만큼 뺀다. 배포 설정은 0
    index_drop_ratio: float = 0.0

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "RetrievalConfig":
        cfg = cls(
            top_k=int(config["top_k"]),
            chunk_size=int(config["chunk_size"]),
            chunk_overlap=int(config.get("chunk_overlap", 0)),
            index_drop_ratio=float(config.get("index_drop_ratio", 0.0)),
        )
        if (
            cfg.top_k < 1
            or cfg.chunk_size < 1
            or not 0 <= cfg.chunk_overlap < cfg.chunk_size
            or not 0.0 <= cfg.index_drop_ratio < 1.0  # NaN도 여기서 걸린다
        ):
            raise ValueError(f"invalid retrieval config: {cfg}")
        return cfg


DROP_SALT = b"driftsight:index_drop:"
DROP_FETCH_FACTOR = 5  # 제외분을 감안해 top_k의 몇 배를 가져와 거를지


def is_dropped(doc_id: str, ratio: float) -> bool:
    """문서 ID 해시로 제외 여부를 정한다(SCN-005 실행 주의).

    회차 시드와 관계없이 같은 문서가 빠져 재현된다. 해시를 [0, 1) 값으로 바꿔 `ratio` 미만이면
    빼므로, 비율을 키우면 작은 비율에서 빠진 문서를 포함한 채 더 뺀다.
    """
    if ratio <= 0.0:
        return False
    digest = hashlib.sha256(DROP_SALT + doc_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < ratio


@dataclass(frozen=True)
class Chunk:
    doc_id: str
    text: str


@dataclass(frozen=True)
class RetrievedChunk:
    doc_id: str
    text: str
    score: float


class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """L2 정규화된 (len(texts), dim) 행렬."""
        ...


class SentenceTransformerEmbedder:
    """`EMBEDDING_REPO`@`EMBEDDING_REVISION` 로컬 CPU 임베딩 (리비전 고정, model-registry.md)."""

    def __init__(self, repo: str, revision: str | None) -> None:
        from sentence_transformers import SentenceTransformer  # 무거운 import는 사용할 때만

        self.name = self.model_label(repo, revision)
        self._model = SentenceTransformer(repo, revision=revision, device="cpu")

    @staticmethod
    def model_label(repo: str, revision: str | None) -> str:
        """저장되는 모델 식별자 — `저장소@리비전` (model-registry.md > 1. 원칙).

        리비전이 다르면 다른 모델로 보아 임베딩을 섞어 검색하지 않는다.
        """
        return f"{repo}@{revision}" if revision else repo

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        vectors = self._model.encode(list(texts), normalize_embeddings=True)
        return np.asarray(vectors, dtype=np.float32)


def chunk_text(doc_id: str, text: str, cfg: RetrievalConfig) -> list[Chunk]:
    """단어 단위로 `chunk_size`씩, `chunk_overlap`만큼 겹쳐 자른다."""
    words = text.split()
    if not words:
        return []
    step = cfg.chunk_size - cfg.chunk_overlap
    return [
        Chunk(doc_id, " ".join(words[i : i + cfg.chunk_size]))
        for i in range(0, max(len(words) - cfg.chunk_overlap, 1), step)
    ]


def load_corpus_jsonl(path: Path) -> list[dict[str, Any]]:
    """`model` 파트 `prepare_msmarco` 출력(corpus.jsonl: doc_id·text …)을 읽는다."""
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class SearchIndex(Protocol):
    """검색 백엔드 — 운영은 `PgVectorIndex`, 테스트·대체는 `VectorIndex`(메모리)."""

    cfg: RetrievalConfig

    async def search(self, query: str, top_k: int) -> list[RetrievedChunk]: ...


class VectorIndex:
    """정규화 임베딩 행렬에 대한 정확 코사인 검색(프로세스 메모리)."""

    def __init__(self, embedder: Embedder, cfg: RetrievalConfig) -> None:
        self.embedder = embedder
        self.cfg = cfg
        self._chunks: list[Chunk] = []
        self._matrix = np.zeros((0, 0), dtype=np.float32)

    def __len__(self) -> int:
        return len(self._chunks)

    def build(self, docs: Iterable[dict[str, Any]]) -> None:
        chunks = [c for d in docs for c in chunk_text(str(d["doc_id"]), str(d["text"]), self.cfg)]
        self._chunks = chunks
        self._matrix = self.embedder.embed([c.text for c in chunks]) if chunks else self._matrix
        logger.info("rag index built: %d chunks", len(chunks))

    async def search(self, query: str, top_k: int) -> list[RetrievedChunk]:
        if not self._chunks:
            return []
        q = self.embedder.embed([query])[0]
        scores = self._matrix @ q
        order = np.argsort(-scores)[:top_k]
        return [
            RetrievedChunk(self._chunks[i].doc_id, self._chunks[i].text, float(scores[i]))
            for i in order
        ]


class PgVectorIndex:
    """`corpus_chunks`(pgvector)에서 현재 검색 설정 버전의 청크를 코사인 거리로 검색한다.

    DB를 쓸 수 없거나 검색 설정 버전이 등록되지 않았으면 빈 결과를 돌려준다 —
    감시 대상 서비스는 문맥 없이라도 응답한다 (policies.md > 6.2).
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        cfg: RetrievalConfig,
        retrieval_version_id: int | None,
    ) -> None:
        self._sessions = session_factory
        self.embedder = embedder
        self.cfg = cfg
        self.retrieval_version_id = retrieval_version_id

    async def search(self, query: str, top_k: int) -> list[RetrievedChunk]:
        if self.retrieval_version_id is None:
            return []
        q = self.embedder.embed([query])[0].tolist()
        distance = CorpusChunk.embedding.cosine_distance(q)
        stmt = (
            select(CorpusChunk.doc_id, CorpusChunk.text, distance.label("distance"))
            .where(CorpusChunk.retrieval_version_id == self.retrieval_version_id)
            .order_by(distance)
            .limit(top_k)
        )
        try:
            async with self._sessions() as session:
                rows = (await session.execute(stmt)).all()
        except Exception as exc:  # noqa: BLE001 — 검색 실패가 응답을 막지 않는다
            logger.warning("corpus search failed: %s", type(exc).__name__)
            return []
        return [RetrievedChunk(r.doc_id, r.text, 1.0 - float(r.distance)) for r in rows]


class Retriever:
    """`rag.retrieve` 스팬을 남기며 검색한다."""

    def __init__(self, index: SearchIndex, tracer: Tracer | None = None) -> None:
        self.index = index
        self._tracer = tracer or trace.get_tracer("driftsight.rag")

    async def retrieve(self, question: str) -> list[RetrievedChunk]:
        cfg = self.index.cfg
        with self._tracer.start_as_current_span("rag.retrieve") as span:
            if cfg.index_drop_ratio > 0.0:
                # 인덱스를 고치지 않고 후보를 더 가져와 제외 문서를 거른다(재색인 없음)
                fetch = max(
                    cfg.top_k * DROP_FETCH_FACTOR, math.ceil(cfg.top_k / (1 - cfg.index_drop_ratio))
                )
                candidates = await self.index.search(question, fetch)
                hits = [h for h in candidates if not is_dropped(h.doc_id, cfg.index_drop_ratio)]
                hits = hits[: cfg.top_k]
            else:
                hits = await self.index.search(question, cfg.top_k)
            span.set_attributes(
                sanitize(
                    {
                        A.RETRIEVAL_TOP_K: cfg.top_k,
                        A.RETRIEVAL_CHUNK_SIZE: cfg.chunk_size,
                        A.RETRIEVAL_DOC_COUNT: len(hits),  # top_k와 다르면 인덱스 이상 신호
                        A.RETRIEVAL_DOC_IDS: [h.doc_id for h in hits],
                        A.RETRIEVAL_TOP_SCORE: hits[0].score if hits else None,
                        **contexts_attributes([{"doc_id": h.doc_id, "text": h.text} for h in hits]),
                    }
                )
            )
            return hits
