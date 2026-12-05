"""워커 메트릭 — telemetry.md > 5. 메트릭 명세 (계층 B).

`app.eval.queue.depth`가 단조 증가하면 검사가 생성 속도를 못 따라간다는 신호다.
MeterProvider를 설정하지 않으면 전역 no-op meter로 기록되어 테스트에 영향이 없다.
"""

from dataclasses import dataclass

from opentelemetry import metrics
from opentelemetry.metrics import Counter, Histogram, Meter, _Gauge

from src.sdk.metrics import METER_NAME


@dataclass(frozen=True)
class WorkerMetrics:
    queue_depth: _Gauge
    job_duration: Histogram  # ms, 레이블 stage
    stage1_batch_size: Histogram  # 레이블 detector
    job_failed: Counter  # 레이블 reason(inference/llm/parse)
    routed: Counter  # 레이블 reason(threshold/sample/none)

    @classmethod
    def create(cls, meter: Meter | None = None) -> "WorkerMetrics":
        m = meter or metrics.get_meter(METER_NAME)
        return cls(
            queue_depth=m.create_gauge("app.eval.queue.depth", description="검사 대기 작업 수"),
            job_duration=m.create_histogram("app.eval.job.duration", unit="ms"),
            stage1_batch_size=m.create_histogram("app.eval.stage1.batch_size"),
            job_failed=m.create_counter("app.eval.job.failed"),
            routed=m.create_counter("app.eval.routed.count", description="라우팅 판정 수"),
        )
