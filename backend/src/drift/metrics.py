"""Drift Monitor 메트릭 — telemetry.md > 5. 메트릭 명세 (계층 B).

MeterProvider를 설정하지 않으면 전역 no-op meter로 기록되어 테스트에 영향이 없다.
"""

from dataclasses import dataclass

from opentelemetry import metrics
from opentelemetry.metrics import Counter, Meter

from src.sdk.metrics import METER_NAME


@dataclass(frozen=True)
class DriftMetrics:
    window_evaluated: Counter  # 레이블 detector, metric, deferred
    detected: Counter  # 레이블 detector, metric
    incident_created: Counter  # 레이블 metric
    notification_sent: Counter  # 레이블 channel, status

    @classmethod
    def create(cls, meter: Meter | None = None) -> "DriftMetrics":
        m = meter or metrics.get_meter(METER_NAME)
        return cls(
            window_evaluated=m.create_counter(
                "app.drift.window.evaluated", description="평가한 시간 창 수"
            ),
            detected=m.create_counter("app.drift.detected.count", description="저하 판정 수"),
            incident_created=m.create_counter(
                "app.incident.created.count", description="생성된 인시던트 수"
            ),
            notification_sent=m.create_counter(
                "app.notification.sent.count", description="알림 발송"
            ),
        )
