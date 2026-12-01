"""알림 억제 키와 본문 — DB 없이."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from src.drift.notifications import build_payload, dedup_key
from src.drift.repository import IncidentNotice

T = datetime(2026, 11, 18, 9, 17, 42, tzinfo=UTC)


def notice(metric: str = "quality_score", **kw: object) -> IncidentNotice:
    values: dict[str, object] = {
        "id": uuid.UUID(int=1),
        "metric": metric,
        "detector_name": "fixed_threshold",
        "status": "OPEN",
        "detected_at": T,
        "window_start": datetime(2026, 11, 18, 9, 10, tzinfo=UTC),
        "mean_score": Decimal("0.4000"),
        "hallucination_rate": None,
        "drift_score": Decimal("0.500000"),
        "detector_config": {"threshold": 0.3},
    }
    values.update(kw)
    return IncidentNotice(**values)  # type: ignore[arg-type]


def test_dedup_key_bucket_is_cooldown_length() -> None:
    assert dedup_key("quality_score", "fixed_threshold", T, 1800) == (
        "quality_score:fixed_threshold:2026-11-18T09:00:00+00:00"
    )
    later = datetime(2026, 11, 18, 9, 30, tzinfo=UTC)  # 다음 버킷 시작
    assert dedup_key("quality_score", "fixed_threshold", later, 1800).endswith("T09:30:00+00:00")


def test_payload_for_quality_score() -> None:
    payload = build_payload(notice(), "http://localhost:3000/", "k")
    assert payload["title"] == "품질 저하 감지 — quality_score"
    assert payload["summary"] == "2026-11-18 09:10 UTC 시작 창에서 quality_score 0.4000"
    assert payload["evidence"] == "판정기 fixed_threshold, 기준 대비 악화 폭 +0.5000 (임계값 0.3)"
    assert payload["console_url"] == (
        "http://localhost:3000/incidents?id=00000000-0000-0000-0000-000000000001"
    )
    assert payload["dedup_key"] == "k"
    assert "cause_candidate" not in payload


def test_payload_for_hallucination_rate_without_config() -> None:
    payload = build_payload(
        notice(
            "hallucination_rate",
            mean_score=None,
            hallucination_rate=Decimal("0.6"),
            detector_config=None,
        ),
        "http://c",
        "k",
    )
    assert payload["summary"].endswith("hallucination_rate 0.6000")
    assert "임계값" not in payload["evidence"]


def test_payload_with_cause_candidate_uses_its_evidence() -> None:
    cause = {"label": "prompt: rag-qa-v1 → rag-qa-v1-terse", "evidence": "변경 직후 품질 하락"}
    payload = build_payload(notice(), "http://c", "k", cause)
    assert payload["cause_candidate"] == "prompt: rag-qa-v1 → rag-qa-v1-terse"
    assert payload["evidence"] == "변경 직후 품질 하락"
