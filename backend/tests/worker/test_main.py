"""워커 기동 — 모델 리비전 고정·적재 실패 시 기동 중단(model-registry.md > 1 · 4)."""

from pathlib import Path

import pytest
from pydantic import SecretStr

from src.interfaces.exceptions import DetectorLoadError, PricingNotFoundError
from src.interfaces.stubs import StubDetector, ZeroEmbedder
from src.worker.main import (
    build_judge,
    build_loops,
    build_stage2,
    load_judge_configs,
    load_models,
)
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


REPO = Path(__file__).resolve().parents[3]


def _judge_settings(settings: WorkerSettings, **update: object) -> WorkerSettings:
    base: dict[str, object] = {
        "configs_dir": REPO / "configs",
        "anthropic_api_key": SecretStr("test-key"),
    }
    return settings.model_copy(update={**base, **update})


def test_builds_judge_from_repo_configs(settings: WorkerSettings) -> None:
    s = _judge_settings(settings)

    judge = build_judge(s, load_judge_configs(s))

    assert judge.name == "claude-sonnet-5-5-judge-v1"


def test_judge_requires_api_key(settings: WorkerSettings) -> None:
    s = _judge_settings(settings, anthropic_api_key=None)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        build_judge(s, load_judge_configs(s))


def test_judge_model_must_differ_from_generation_model(settings: WorkerSettings) -> None:
    s = _judge_settings(settings, llm_judge_model="claude-haiku-4-5-20251001")
    with pytest.raises(ValueError, match="differ"):
        build_judge(s, load_judge_configs(s))


def test_unpriced_judge_model_stops_startup(settings: WorkerSettings) -> None:
    s = _judge_settings(settings, llm_judge_model="claude-unknown")
    with pytest.raises(PricingNotFoundError):
        build_judge(s, load_judge_configs(s))


@pytest.mark.asyncio
async def test_stage2_can_be_turned_off(settings: WorkerSettings) -> None:
    s = settings.model_copy(update={"worker_llm_stage_enabled": False})
    assert await build_stage2(s, None, WorkerMetrics.create()) is None  # type: ignore[arg-type]
