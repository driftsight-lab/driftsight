"""워커 설정 — 변수명·기본값은 docs/ops/env-setup.md > Worker."""

import os
import socket
from functools import lru_cache

from pydantic import Field

from src.shared.config import BaseAppSettings


class WorkerSettings(BaseAppSettings):
    # policies.md > 2.1 — N=16건 또는 T초. Detector 배치 상한 16(interfaces.md > 5.1)
    worker_batch_size: int = Field(default=16, ge=1, le=16)
    worker_poll_interval_seconds: float = Field(default=2, gt=0)
    worker_concurrency: int = Field(default=4, ge=1)


def default_worker_id() -> str:
    """`eval_jobs.locked_by` — 어느 프로세스가 점유했는지 추적용."""
    return f"{socket.gethostname()}:{os.getpid()}"[:100]


@lru_cache(maxsize=1)
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다
