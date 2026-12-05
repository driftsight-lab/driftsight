"""Slack Webhook 발송기 — 실제 발송 없이 `httpx.MockTransport`로 응답을 흉내 낸다."""

import json

import httpx
import pytest

from src.drift.notifier import SlackWebhookNotifier, render
from src.interfaces.exceptions import NotificationPermanentError, NotificationTransientError
from src.interfaces.protocols import Notifier
from src.interfaces.types import NotificationPayload

URL = "https://hooks.slack.test/services/T000/B000/placeholder"
PAYLOAD: NotificationPayload = {
    "title": "품질 저하 감지 — quality_score",
    "summary": "09:00 창 품질 점수 0.40 (기준 0.90, -0.50)",
    "console_url": "http://localhost:3000/incidents?id=abc",
    "dedup_key": "quality_score:fixed_threshold:2026-11-18T09:00:00+00:00",
}


def notifier(handler: httpx.MockTransport) -> SlackWebhookNotifier:
    return SlackWebhookNotifier(URL, client=httpx.Client(transport=handler))


def test_is_notifier_with_slack_channel() -> None:
    n = SlackWebhookNotifier(URL)
    assert isinstance(n, Notifier)
    assert n.channel == "slack"
    n.close()


def test_posts_rendered_text_to_webhook() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    notifier(httpx.MockTransport(handle)).send(
        {
            **PAYLOAD,
            "cause_candidate": "prompt rag-qa-v1 → rag-qa-v1-terse",
            "evidence": "변경 3분 뒤 하락",
        }
    )
    (req,) = seen
    assert str(req.url) == URL and req.method == "POST"
    text = json.loads(req.content)["text"]
    assert text.splitlines() == [
        "*품질 저하 감지 — quality_score*",
        "09:00 창 품질 점수 0.40 (기준 0.90, -0.50)",
        "원인 후보 1순위: prompt rag-qa-v1 → rag-qa-v1-terse",
        "근거: 변경 3분 뒤 하락",
        "<http://localhost:3000/incidents?id=abc|콘솔에서 인시던트 보기>",
    ]


def test_render_omits_missing_cause() -> None:
    text = render(PAYLOAD)["text"]
    assert "원인 후보" not in text and "근거" not in text


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retryable_status(status: int) -> None:
    n = notifier(httpx.MockTransport(lambda _: httpx.Response(status)))
    with pytest.raises(NotificationTransientError) as err:
        n.send(PAYLOAD)
    assert err.value.retryable and URL not in str(err.value)


@pytest.mark.parametrize("status", [400, 403, 404, 410])
def test_permanent_status(status: int) -> None:
    n = notifier(httpx.MockTransport(lambda _: httpx.Response(status)))
    with pytest.raises(NotificationPermanentError) as err:
        n.send(PAYLOAD)
    assert not err.value.retryable and str(err.value) == f"HTTP {status}"


@pytest.mark.parametrize(
    "exc", [httpx.ReadTimeout("slow"), httpx.ConnectError("refused to " + URL)]
)
def test_network_errors_are_transient_without_url(exc: Exception) -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        raise exc

    with pytest.raises(NotificationTransientError) as err:
        notifier(httpx.MockTransport(handle)).send(PAYLOAD)
    assert URL not in str(err.value) and err.value.__cause__ is None


def test_empty_url_is_rejected() -> None:
    with pytest.raises(ValueError):
        SlackWebhookNotifier("")
