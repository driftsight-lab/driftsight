"""워커 설정 — 변수명·기본값은 docs/ops/env-setup.md > Worker."""

import os
import socket
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator

from src.shared.config import BaseAppSettings


class WorkerSettings(BaseAppSettings):
    # policies.md > 2.1 — N=16건 또는 T초. Detector 배치 상한 16(interfaces.md > 5.1)
    worker_batch_size: int = Field(default=16, ge=1, le=16)
    worker_poll_interval_seconds: float = Field(default=2, gt=0)
    worker_concurrency: int = Field(default=4, ge=1)
    # policies.md > 3.2 — τ·r 초기값. routing 변경 이력이 있으면 그쪽이 우선한다
    worker_onnx_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    worker_sample_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    otel_exporter_otlp_endpoint: str | None = None  # 없으면 메트릭을 내보내지 않는다
    otel_service_name: str = "worker"
    # model-registry.md > 4 · 5 — 리비전은 커밋 해시로 고정
    detector_repo: str = "KRLabsOrg/lettucedect-base-modernbert-en-v1"
    detector_revision: str | None = None
    detector_format: Literal["onnx-fp32", "onnx-int8"] = "onnx-fp32"
    detector_onnx_dir: Path = Path("/app/models/lettucedetect-onnx")
    embedding_repo: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str | None = None
    # 2단계 채점 (policies.md > 3.2 · 6.2, ADR-015). 채점 프롬프트·단가표는 configs/에서 읽는다
    worker_llm_stage_enabled: bool = True
    anthropic_api_key: SecretStr | None = None
    llm_judge_model: str = "claude-sonnet-5-5"
    llm_judge_max_tokens: int = Field(default=8192, ge=1)
    llm_budget_usd: Decimal = Field(default=Decimal("200"), ge=0)
    configs_dir: Path = Path("configs")

    @field_validator(
        "detector_revision",
        "embedding_revision",
        "otel_exporter_otlp_endpoint",
        "anthropic_api_key",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        """`.env.example`의 빈 값(`EMBEDDING_REVISION=`)은 미설정으로 본다."""
        return None if isinstance(value, str) and not value.strip() else value


def default_worker_id() -> str:
    """`eval_jobs.locked_by` — 어느 프로세스가 점유했는지 추적용."""
    return f"{socket.gethostname()}:{os.getpid()}"[:100]


@lru_cache(maxsize=1)
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다
