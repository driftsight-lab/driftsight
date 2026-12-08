"""Drift Monitor 설정 — 변수명·기본값은 docs/ops/env-setup.md > Drift Monitor.

창 길이·쿨다운과 불변식 검증(policies.md > 2.2)은 `BaseAppSettings`가 맡는다.
"""

from functools import lru_cache
from typing import Self

from pydantic import Field, SecretStr, field_validator, model_validator

from src.drift.ks_test import DEFAULT_ALPHA
from src.shared.config import BaseAppSettings
from src.shared.models.enums import DetectorName, QualityMetric
from src.worker.embedder import model_label

Pair = tuple[str, str]  # (detector_name, metric)


def parse_pairs(raw: str) -> list[Pair]:
    """`fixed_threshold:quality_score,ks_test:quality_score` → [(판정기, 지표), ...]."""
    pairs: list[Pair] = []
    for item in raw.split(","):
        if not item.strip():
            continue
        detector, sep, metric = item.strip().partition(":")
        if not sep or detector not in set(DetectorName) or metric not in set(QualityMetric):
            raise ValueError(f"invalid detector:metric pair {item.strip()!r}")
        if (detector, metric) in pairs:
            raise ValueError(f"duplicated detector:metric pair {item.strip()!r}")
        pairs.append((detector, metric))
    return pairs


class DriftSettings(BaseAppSettings):
    # 판정할 판정기·지표 쌍 (policies.md > 3.4 — 판정기마다 독립 기록)
    drift_detectors: str = "fixed_threshold:quality_score,fixed_threshold:hallucination_rate"
    # 인시던트를 만드는 1쌍 (policies.md > 3.4 — 설정된 1종만 인시던트를 만든다)
    drift_incident_detector: str = "fixed_threshold:quality_score"
    # 창 종료 후 검사 완료를 기다리는 정착 지연 (policies.md > 3.4 판정 시점)
    drift_settle_seconds: int = Field(default=30, ge=0)
    # fixed_threshold 판정기의 악화 폭 임계값 (baseline 대비 품질 점수 하락·환각 비율 상승)
    drift_threshold_ratio: float = Field(default=0.3, ge=0.0, le=1.0)
    # ks_test 판정기의 유의수준 α — 단측 KS 검정 p < α이면 저하. 초기값은 과제 C 실험에서 조정한다
    drift_ks_alpha: float = Field(default=DEFAULT_ALPHA, gt=0.0, lt=1.0)
    # embedding_distance 판정기의 코사인 거리 임계값(0~2). 기본값 없음 — 정상 구간 분위수
    # 보정 결과로 정한다(ADR-029). 이 판정기를 DRIFT_DETECTORS에 넣으면 필수다
    drift_embedding_threshold: float | None = Field(default=None, ge=0.0, le=2.0)
    # 워커와 같은 임베딩 모델 — 같은 model_name끼리만 비교한다(erd.md > embeddings 비고)
    embedding_repo: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str | None = None
    # 품질 알림 (policies.md > 3.6). 비어 있으면 알림 없이 동작한다
    slack_webhook_url_quality: SecretStr | None = None
    # 원인 분석 에이전트 서비스 주소 (api.md > 13). 비어 있으면 규칙 기반 결과로 닫는다
    agent_url: str | None = None
    # 알림 본문의 콘솔 링크 기준 주소 (브라우저에서 여는 프론트엔드 주소)
    console_public_url: str = "http://localhost:3000"
    otel_exporter_otlp_endpoint: str | None = None  # 없으면 메트릭을 내보내지 않는다
    otel_service_name: str = "drift"

    @field_validator(
        "otel_exporter_otlp_endpoint",
        "slack_webhook_url_quality",
        "agent_url",
        "drift_embedding_threshold",
        "embedding_revision",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def detector_pairs(self) -> list[Pair]:
        return parse_pairs(self.drift_detectors)

    @property
    def embedding_model_name(self) -> str:
        """워커가 `embeddings.model_name`에 쓰는 값과 같은 `저장소@리비전`."""
        return model_label(self.embedding_repo, self.embedding_revision)

    @property
    def incident_pair(self) -> Pair:
        (pair,) = parse_pairs(self.drift_incident_detector)
        return pair

    @model_validator(mode="after")
    def _check_drift(self) -> Self:
        pairs = parse_pairs(self.drift_detectors)
        if not pairs:
            raise ValueError("DRIFT_DETECTORS must list at least one detector:metric pair")
        incident = parse_pairs(self.drift_incident_detector)
        if len(incident) != 1 or incident[0] not in pairs:
            raise ValueError("DRIFT_INCIDENT_DETECTOR must be one pair listed in DRIFT_DETECTORS")
        uses_embedding = any(d == DetectorName.EMBEDDING_DISTANCE for d, _ in pairs)
        if uses_embedding and self.drift_embedding_threshold is None:
            raise ValueError("DRIFT_EMBEDDING_THRESHOLD is required for embedding_distance")
        if not self.drift_settle_seconds < self.drift_window_seconds:
            raise ValueError("DRIFT_SETTLE_SECONDS must be < DRIFT_WINDOW_MINUTES")
        return self


@lru_cache(maxsize=1)
def get_drift_settings() -> DriftSettings:
    return DriftSettings()  # type: ignore[call-arg]  # 값은 환경 변수에서 채운다
