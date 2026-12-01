"""워커 기동 — 모델 리비전 고정·적재 실패 시 기동 중단(model-registry.md > 1 · 4)."""

from pathlib import Path

import pytest

from src.interfaces.exceptions import DetectorLoadError
from src.interfaces.stubs import StubDetector, ZeroEmbedder
from src.worker.main import build_loops, load_models
from src.worker.metrics import WorkerMetrics
from src.worker.settings import WorkerSettings


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> WorkerSettings:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("DETECTOR_REVISION", "bbd77832f52f9bd87546a3924c032467921f5c34")
    monkeypatch.setenv("EMBEDDING_REVISION", "1110a243fdf4706b3f48f1d95db1a4f5529b4d41")
    monkeypatch.setenv("DETECTOR_ONNX_DIR", str(tmp_path / "missing"))
    monkeypatch.setenv("WORKER_CONCURRENCY", "3")
    return WorkerSettings()  # type: ignore[call-arg]


def test_refuses_unpinned_revision(settings: WorkerSettings) -> None:
    with pytest.raises(ValueError, match="pinned"):
        load_models(settings.model_copy(update={"detector_revision": None}))


def test_missing_onnx_dir_stops_startup(settings: WorkerSettings) -> None:
    with pytest.raises(DetectorLoadError):
        load_models(settings)


def test_builds_one_loop_per_concurrency_with_distinct_ids(settings: WorkerSettings) -> None:
    loops = build_loops(settings, None, StubDetector(), ZeroEmbedder(), WorkerMetrics.create())  # type: ignore[arg-type]

    ids = {loop._queue.worker_id for loop in loops}  # type: ignore[attr-defined]
    assert len(loops) == len(ids) == 3
