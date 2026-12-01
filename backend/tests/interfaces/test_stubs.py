"""더미 구현체 — 9.1 더미가 9.2 공통 계약 검사를 통과하는지."""

import pytest

from src.interfaces.exceptions import LLMPermanentError
from src.interfaces.protocols import LLMClient, Notifier
from src.interfaces.stubs import (
    AlwaysDriftDetector,
    CapturingNotifier,
    NeverDriftDetector,
    NullNotifier,
    RecordedLLMClient,
    StubDetector,
    StubJudge,
    ZeroEmbedder,
)
from src.interfaces.types import NotificationPayload
from tests.interfaces import contract


def test_stub_detector_meets_contract() -> None:
    contract.check_detector(StubDetector())


def test_stub_judge_meets_contract() -> None:
    contract.check_judge(StubJudge())


@pytest.mark.parametrize("detector", [AlwaysDriftDetector(), NeverDriftDetector()])
def test_drift_stubs_meet_contract(detector: AlwaysDriftDetector) -> None:
    contract.check_drift_detector(detector)


def test_always_and_never_drift_verdicts() -> None:
    baseline = [contract.window(100) for _ in range(12)]
    current = contract.window(100)

    assert AlwaysDriftDetector().judge(current, baseline)["is_drift"] is True
    assert NeverDriftDetector().judge(current, baseline)["is_drift"] is False


def test_zero_embedder_meets_contract() -> None:
    contract.check_embedder(ZeroEmbedder())


def test_recorded_llm_client_replays_in_order() -> None:
    usage = {"input_tokens": 1, "output_tokens": 2}
    client = RecordedLLMClient(
        responses=[
            {"text": "a", "model": "m", "usage": usage, "latency_ms": 1},
            {"text": "b", "model": "m", "usage": usage, "latency_ms": 1},
        ]
    )
    messages = [{"role": "user", "content": "hi"}]

    assert isinstance(client, LLMClient)
    assert client.complete(messages, "m", 10)["text"] == "a"
    assert client.complete(messages, "m", 10)["text"] == "b"
    with pytest.raises(LLMPermanentError):
        client.complete(messages, "m", 10)


def test_capturing_notifier_records_payload() -> None:
    payload: NotificationPayload = {
        "title": "t",
        "summary": "s",
        "console_url": "http://localhost/incidents/1",
        "dedup_key": "quality_score:fixed_threshold:2026120100",
    }
    notifier = CapturingNotifier()

    notifier.send(payload)

    assert isinstance(notifier, Notifier) and isinstance(NullNotifier(), Notifier)
    assert notifier.sent == [payload]
