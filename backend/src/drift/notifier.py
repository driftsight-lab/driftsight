"""Slack Incoming Webhook 발송기 — `Notifier` 구현체 (ADR-011, interfaces.md > 5.8).

- 응답 2xx만 성공이다. 429·5xx·타임아웃·연결 오류는 `NotificationTransientError`(재시도 대상),
  그 밖의 4xx(400 페이로드 오류·404 Webhook 폐기 등)는 `NotificationPermanentError`다.
- 예외 메시지에는 상태 코드·예외 종류만 담는다. Webhook URL은 비밀값이라 남기지 않는다(ADR-021).
- 중복 발송 억제는 이 계층의 책임이 아니다. 호출자가 `notifications` 테이블로 처리한다.
"""

import httpx

from src.interfaces.exceptions import NotificationPermanentError, NotificationTransientError
from src.interfaces.types import NotificationChannel, NotificationPayload


def render(payload: NotificationPayload) -> dict[str, str]:
    """Slack 메시지 본문(mrkdwn). 콘솔 UI와 같이 한국어로 쓴다(ADR-016)."""
    lines = [f"*{payload['title']}*", payload["summary"]]
    if payload.get("cause_candidate"):
        lines.append(f"원인 후보 1순위: {payload['cause_candidate']}")
    if payload.get("evidence"):
        lines.append(f"근거: {payload['evidence']}")
    lines.append(f"<{payload['console_url']}|콘솔에서 인시던트 보기>")
    return {"text": "\n".join(lines)}


class SlackWebhookNotifier:
    def __init__(
        self,
        webhook_url: str,
        *,
        timeout_sec: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not webhook_url:
            raise ValueError("Slack webhook URL is required")
        self._url = webhook_url
        self._client = client or httpx.Client(timeout=timeout_sec)

    @property
    def channel(self) -> str:
        return NotificationChannel.SLACK

    def send(self, payload: NotificationPayload) -> None:
        try:
            response = self._client.post(self._url, json=render(payload))
        except httpx.TimeoutException as exc:
            raise NotificationTransientError(f"timeout: {type(exc).__name__}") from None
        except httpx.TransportError as exc:
            raise NotificationTransientError(f"transport: {type(exc).__name__}") from None
        status = response.status_code
        if 200 <= status < 300:
            return
        if status == 429 or status >= 500:
            raise NotificationTransientError(f"HTTP {status}")
        raise NotificationPermanentError(f"HTTP {status}")

    def close(self) -> None:
        self._client.close()
