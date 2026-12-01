"""워커 설정 — env-setup.md > Worker 기본값과 배치 상한(interfaces.md > 5.1)."""

import pytest
from pydantic import ValidationError

from src.worker.settings import WorkerSettings, default_worker_id


@pytest.fixture(autouse=True)
def _db_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")


def test_defaults() -> None:
    s = WorkerSettings()  # type: ignore[call-arg]
    assert (s.worker_batch_size, s.worker_poll_interval_seconds, s.worker_concurrency) == (16, 2, 4)


def test_batch_size_above_detector_limit_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKER_BATCH_SIZE", "17")
    with pytest.raises(ValidationError):
        WorkerSettings()  # type: ignore[call-arg]


def test_worker_id_fits_locked_by_column() -> None:
    assert 0 < len(default_worker_id()) <= 100


def test_blank_embedding_revision_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_REVISION", "")
    assert WorkerSettings().embedding_revision is None  # type: ignore[call-arg]


def test_detector_defaults_to_fp32_until_int8_model_arrives() -> None:
    s = WorkerSettings()  # type: ignore[call-arg]
    assert (s.detector_format, s.detector_revision) == ("onnx-fp32", None)


def test_unknown_detector_format_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DETECTOR_FORMAT", "pytorch")
    with pytest.raises(ValidationError):
        WorkerSettings()  # type: ignore[call-arg]
