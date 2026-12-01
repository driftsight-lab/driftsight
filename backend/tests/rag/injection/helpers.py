"""주입 테스트 공용 — 실제 configs/ 스냅샷과 가짜 RAG 런타임."""

from pathlib import Path

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from src.rag.generate import Generator, ModelConfig, PromptTemplate
from src.rag.main import RagRuntime
from src.rag.retrieve import RetrievalConfig, Retriever, VectorIndex
from src.shared.versioning import ConfigSnapshot, VersionContext, VersionRef, load_snapshot
from tests.rag.fakes import HashEmbedder
from tests.rag.test_generate import PRICING, FakeClient

REPO = Path(__file__).resolve().parents[4]
CONFIGS = REPO / "configs"
DEPLOY_FILES = {
    "prompt": "prompts/rag-qa-v1.md",
    "model": "models/rag-gen-v1.yaml",
    "retrieval": "retrieval/rag-retrieval-v1.yaml",
}


def deployed_snapshots() -> dict[str, ConfigSnapshot]:
    return {k: load_snapshot(CONFIGS / f, root=REPO) for k, f in DEPLOY_FILES.items()}


def fake_runtime(
    versions: VersionContext | None,
    *,
    client: FakeClient | None = None,
    memory: InMemorySpanExporter | None = None,
) -> RagRuntime:
    provider = TracerProvider()
    if memory is not None:
        provider.add_span_processor(SimpleSpanProcessor(memory))
    tracer = provider.get_tracer("t")
    deployed = deployed_snapshots()
    index = VectorIndex(HashEmbedder(), RetrievalConfig.from_config(deployed["retrieval"].config))
    index.build([{"doc_id": "d1", "text": "paris is the capital of france"}])
    return RagRuntime(
        retriever=Retriever(index, tracer),
        generator=Generator(
            client or FakeClient(),
            ModelConfig.from_config(deployed["model"].config),
            cost=PRICING,
            tracer_provider=provider,
        ),
        template=PromptTemplate("rag-qa-v1", str(deployed["prompt"].config["text"])),
        versions=versions,
        service_name="rag",
        tracer=tracer,
        deployed=deployed,
    )


def versions_from(refs: dict[str, VersionRef]) -> VersionContext:
    return VersionContext(prompt=refs["prompt"], model=refs["model"], retrieval=refs["retrieval"])
