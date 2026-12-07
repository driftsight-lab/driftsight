"""검색 — 청크 분할·코사인 검색·`rag.retrieve` 스팬 속성 (telemetry.md > 3.3)."""

import json
from pathlib import Path

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from src.rag.retrieve import (
    PgVectorIndex,
    RetrievalConfig,
    RetrievedChunk,
    Retriever,
    VectorIndex,
    chunk_text,
    is_dropped,
    load_corpus_jsonl,
)
from tests.rag.fakes import HashEmbedder

CFG = RetrievalConfig(top_k=2, chunk_size=5, chunk_overlap=1)
DOCS = [
    {"doc_id": "d1", "text": "the eiffel tower is in paris france"},
    {"doc_id": "d2", "text": "python is a programming language"},
    {"doc_id": "d3", "text": "paris is the capital of france"},
]


def test_chunk_overlap() -> None:
    chunks = chunk_text("d", "a b c d e f g h i", CFG)

    assert [c.text for c in chunks] == ["a b c d e", "e f g h i"]


def test_config_validation() -> None:
    assert RetrievalConfig.from_config({"top_k": 4, "chunk_size": 200}).chunk_overlap == 0
    with pytest.raises(ValueError):
        RetrievalConfig.from_config({"top_k": 0, "chunk_size": 10})
    with pytest.raises(ValueError):
        RetrievalConfig.from_config({"top_k": 1, "chunk_size": 10, "chunk_overlap": 10})


def test_index_drop_ratio_config() -> None:
    assert RetrievalConfig.from_config({"top_k": 4, "chunk_size": 200}).index_drop_ratio == 0.0
    got = RetrievalConfig.from_config({"top_k": 4, "chunk_size": 200, "index_drop_ratio": 0.3})
    assert got.index_drop_ratio == 0.3
    for bad in (1.0, -0.1, float("nan")):
        with pytest.raises(ValueError):
            RetrievalConfig.from_config({"top_k": 4, "chunk_size": 200, "index_drop_ratio": bad})


def test_is_dropped_is_fixed_nested_and_close_to_ratio() -> None:
    ids = [f"doc-{i}" for i in range(10_000)]
    at_30 = {d for d in ids if is_dropped(d, 0.3)}
    at_50 = {d for d in ids if is_dropped(d, 0.5)}

    assert not any(is_dropped(d, 0.0) for d in ids)
    assert at_30 == {d for d in ids if is_dropped(d, 0.3)}  # 같은 문서가 빠진다(회차 무관)
    assert at_30 <= at_50  # 비율을 키우면 이전에 빠진 문서를 포함한다
    assert abs(len(at_30) / len(ids) - 0.3) < 0.02


class ListIndex:
    """점수 순 고정 후보를 돌려주는 검색 백엔드(요청한 개수만큼)."""

    def __init__(self, cfg: RetrievalConfig, doc_ids: list[str]) -> None:
        self.cfg = cfg
        self.calls: list[int] = []
        self._hits = [RetrievedChunk(d, d, 1.0 - i / 100) for i, d in enumerate(doc_ids)]

    async def search(self, query: str, top_k: int) -> list[RetrievedChunk]:
        self.calls.append(top_k)
        return self._hits[:top_k]


@pytest.mark.asyncio
async def test_retrieve_drops_fixed_docs_and_keeps_top_k() -> None:
    ids = [f"doc-{i}" for i in range(40)]
    cfg = RetrievalConfig(top_k=4, chunk_size=200, index_drop_ratio=0.3)
    index = ListIndex(cfg, ids)

    hits = await Retriever(index).retrieve("q")

    kept = [d for d in ids if not is_dropped(d, 0.3)]
    assert [h.doc_id for h in hits] == kept[:4]  # 점수 순서는 그대로, 제외 문서만 빠짐
    assert index.calls == [20]  # top_k × 5만큼 가져와 거른다


@pytest.mark.asyncio
async def test_retrieve_without_drop_asks_top_k_only() -> None:
    index = ListIndex(RetrievalConfig(top_k=4, chunk_size=200), [f"doc-{i}" for i in range(10)])
    hits = await Retriever(index).retrieve("q")
    assert [h.doc_id for h in hits] == ["doc-0", "doc-1", "doc-2", "doc-3"]
    assert index.calls == [4]


@pytest.mark.asyncio
async def test_search_ranks_relevant_docs_first() -> None:
    index = VectorIndex(HashEmbedder(), CFG)
    index.build(DOCS)

    hits = await index.search("capital of france paris", top_k=2)

    assert {h.doc_id for h in hits} <= {"d1", "d3"}
    assert hits[0].score >= hits[1].score


@pytest.mark.asyncio
async def test_empty_index_returns_nothing() -> None:
    assert await VectorIndex(HashEmbedder(), CFG).search("q", 3) == []


def test_load_corpus_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text("\n".join(json.dumps(d) for d in DOCS) + "\n", encoding="utf-8")

    assert [d["doc_id"] for d in load_corpus_jsonl(path)] == ["d1", "d2", "d3"]


@pytest.mark.asyncio
async def test_retrieve_span_attributes() -> None:
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    index = VectorIndex(HashEmbedder(), CFG)
    index.build(DOCS)

    hits = await Retriever(index, provider.get_tracer("t")).retrieve("paris france")

    (span,) = memory.get_finished_spans()
    attrs = dict(span.attributes or {})
    assert span.name == "rag.retrieve"
    assert attrs["app.retrieval.top_k"] == 2
    assert attrs["app.retrieval.chunk_size"] == 5
    assert attrs["app.retrieval.doc_count"] == len(hits)
    assert list(attrs["app.retrieval.doc_ids"]) == [h.doc_id for h in hits]
    assert json.loads(str(attrs["app.content.contexts"]))[0]["doc_id"] == hits[0].doc_id


@pytest.mark.asyncio
async def test_pgvector_index_without_version_returns_nothing() -> None:
    # 검색 설정 버전이 등록되지 않았으면(DB 다운 등) DB에 가지 않고 빈 결과
    index = PgVectorIndex(None, HashEmbedder(), CFG, retrieval_version_id=None)  # type: ignore[arg-type]

    assert await index.search("q", 3) == []


def test_embedding_model_label_includes_revision() -> None:
    # model-registry.md > 1. 원칙 — model_name은 저장소 슬러그와 리비전을 모두 담는다
    from src.rag.retrieve import SentenceTransformerEmbedder

    label = SentenceTransformerEmbedder.model_label(
        "sentence-transformers/all-MiniLM-L6-v2", "abc123"
    )

    assert label == "sentence-transformers/all-MiniLM-L6-v2@abc123"
    assert SentenceTransformerEmbedder.model_label("repo", None) == "repo"
    assert (
        len(
            SentenceTransformerEmbedder.model_label(
                "sentence-transformers/all-MiniLM-L6-v2", "f" * 40
            )
        )
        <= 100
    )
