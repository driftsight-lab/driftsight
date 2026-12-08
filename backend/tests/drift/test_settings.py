"""Drift Monitor 설정 — 판정기 쌍 해석과 기동 시 검증(policies.md > 2.2 · 3.4)."""

import pytest
from pydantic import ValidationError

from src.drift.detectors import DetectorBinding, build_bindings
from src.drift.settings import DriftSettings, parse_pairs
from tests.drift.fakes import FakeDetector

DB = "postgresql+asyncpg://u:p@localhost:5432/db"


def settings(**kw: object) -> DriftSettings:
    return DriftSettings(database_url=DB, **kw)  # type: ignore[arg-type]


def test_defaults() -> None:
    s = settings()
    assert s.detector_pairs == [
        ("fixed_threshold", "quality_score"),
        ("fixed_threshold", "hallucination_rate"),
    ]
    assert s.incident_pair == ("fixed_threshold", "quality_score")
    assert s.drift_settle_seconds == 30
    assert s.drift_window_seconds == 300


def test_parse_pairs_ignores_blanks() -> None:
    assert parse_pairs(" ks_test:quality_score , ,") == [("ks_test", "quality_score")]


@pytest.mark.parametrize(
    "raw",
    ["fixed_threshold", "unknown:quality_score", "fixed_threshold:latency", "a:b:c"],
)
def test_parse_pairs_rejects_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_pairs(raw)


def test_duplicated_pair_is_rejected() -> None:
    with pytest.raises(ValueError):
        parse_pairs("ks_test:quality_score,ks_test:quality_score")


def test_incident_pair_must_be_listed() -> None:
    with pytest.raises(ValidationError):
        settings(
            drift_detectors="fixed_threshold:quality_score",
            drift_incident_detector="ks_test:quality_score",
        )


def test_settle_must_be_shorter_than_window() -> None:
    with pytest.raises(ValidationError):
        settings(drift_window_minutes=1, drift_settle_seconds=60)


def test_time_invariant_still_applies() -> None:
    # policies.md > 2.2 — 알림 쿨다운 >= 판정 창
    with pytest.raises(ValidationError):
        settings(drift_window_minutes=60, drift_notify_cooldown_minutes=30)


def test_build_bindings_uses_registry() -> None:
    def make(metric: str, _: DriftSettings) -> DetectorBinding:
        return DetectorBinding(FakeDetector("fixed_threshold", metric), {"threshold": 0.3})

    got = build_bindings(settings(), {"fixed_threshold": make})
    assert [b.pair for b in got] == [
        ("fixed_threshold", "quality_score"),
        ("fixed_threshold", "hallucination_rate"),
    ]


def test_unregistered_detector_stops_startup() -> None:
    with pytest.raises(ValueError, match="not available"):
        build_bindings(settings(), {})


def test_detector_must_judge_requested_metric() -> None:
    def wrong(metric: str, _: DriftSettings) -> DetectorBinding:
        return DetectorBinding(FakeDetector("fixed_threshold", "quality_score"))

    with pytest.raises(ValueError, match="does not judge"):
        build_bindings(settings(), {"fixed_threshold": wrong})


def test_slack_webhook_is_optional_secret() -> None:
    assert settings(slack_webhook_url_quality="").slack_webhook_url_quality is None
    secret = settings(slack_webhook_url_quality="https://hooks.example/x").slack_webhook_url_quality
    assert secret is not None and "hooks.example" not in repr(secret)
    assert settings().console_public_url == "http://localhost:3000"


def test_embedding_distance_requires_threshold() -> None:
    pairs = "fixed_threshold:quality_score,embedding_distance:embedding_distance"
    with pytest.raises(ValidationError, match="DRIFT_EMBEDDING_THRESHOLD"):
        settings(drift_detectors=pairs)
    with pytest.raises(ValidationError, match="DRIFT_EMBEDDING_THRESHOLD"):
        settings(drift_detectors=pairs, drift_embedding_threshold="")  # 빈 값은 미설정
    assert (
        settings(drift_detectors=pairs, drift_embedding_threshold=0.2).drift_embedding_threshold
        == 0.2
    )


def test_ks_alpha_default_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings().drift_ks_alpha == 0.01
    monkeypatch.setenv("DRIFT_KS_ALPHA", "0.05")
    assert settings().drift_ks_alpha == 0.05


@pytest.mark.parametrize("alpha", [0.0, 1.0, -0.1, 1.5, float("nan")])
def test_ks_alpha_range(alpha: float) -> None:
    with pytest.raises(ValidationError):
        settings(drift_ks_alpha=alpha)


def test_embedding_threshold_range() -> None:
    with pytest.raises(ValidationError):
        settings(drift_embedding_threshold=2.5)


def test_embedding_model_name_matches_worker_label() -> None:
    assert settings().embedding_model_name == "sentence-transformers/all-MiniLM-L6-v2"
    got = settings(embedding_repo="r/m", embedding_revision="abc").embedding_model_name
    assert got == "r/m@abc"
