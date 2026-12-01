"""Drift Monitor 실행 진입점 — `python -m src.drift.main`.

APScheduler가 창 길이마다 `DriftMonitor.tick`을 부른다. 첫 실행은 기동 직후이며
재기동 사이에 빠진 창을 최대 12개까지 채운다(policies.md > 3.4 판정 시점).
설정 관계 불변식(policies.md > 2.2)을 어기면 설정 적재 단계에서 기동을 멈춘다.

`drift.evaluate` 스팬은 TracerProvider를 설정하지 않아 내보내지 않는다. OTLP로 보내면
Collector 트레이스 파이프라인을 거쳐 Ingest에 RAG 트레이스로 저장되기 때문이다.
"""

import asyncio
import contextlib
import logging
import signal
from datetime import timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from src.drift.detectors import build_bindings
from src.drift.incidents import IncidentStep
from src.drift.metrics import DriftMetrics
from src.drift.monitor import AfterCommitHook, DriftMonitor
from src.drift.notifications import NotifyStep
from src.drift.notifier import SlackWebhookNotifier
from src.drift.settings import DriftSettings, get_drift_settings
from src.drift.window import window_of
from src.sdk.metrics import setup_metrics
from src.shared.db import get_sessionmaker, utc_now

logger = logging.getLogger("src.drift")


def build_notify(settings: DriftSettings, metrics: DriftMetrics) -> AfterCommitHook | None:
    """품질 알림 Webhook이 없으면 알림 없이 동작한다(policies.md > 3.6)."""
    if settings.slack_webhook_url_quality is None:
        logger.warning("SLACK_WEBHOOK_URL_QUALITY is empty — incidents are not notified")
        return None
    return NotifyStep(
        get_sessionmaker(),
        SlackWebhookNotifier(settings.slack_webhook_url_quality.get_secret_value()),
        cooldown_sec=settings.drift_notify_cooldown_seconds,
        console_base_url=settings.console_public_url,
        metrics=metrics,
    )


def build_monitor(settings: DriftSettings) -> DriftMonitor:
    metrics = DriftMetrics.create()
    return DriftMonitor(
        get_sessionmaker(),
        build_bindings(settings),
        window_sec=settings.drift_window_seconds,
        settle_sec=settings.drift_settle_seconds,
        metrics=metrics,
        on_recorded=IncidentStep(
            settings.incident_pair,
            cooldown_sec=settings.drift_incident_cooldown_seconds,
            metrics=metrics,
        ),
        after_commit=build_notify(settings, metrics),
    )


def schedule(scheduler: AsyncIOScheduler, monitor: DriftMonitor, settings: DriftSettings) -> None:
    """창 경계 + 정착 지연 시각마다 1회. 늦게 깬 실행은 1회로 합친다."""
    window = settings.drift_window_seconds
    first = window_of(utc_now(), window).end + timedelta(seconds=settings.drift_settle_seconds)
    scheduler.add_job(
        monitor.tick,
        IntervalTrigger(seconds=window, start_date=first),
        id="drift-tick",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=window,
    )


async def run(settings: DriftSettings) -> None:
    if settings.otel_exporter_otlp_endpoint:
        setup_metrics(settings.otel_service_name, settings.otel_exporter_otlp_endpoint)
    monitor = build_monitor(settings)
    logger.info(
        "drift monitor started: window=%ss settle=%ss detectors=%s incident=%s",
        settings.drift_window_seconds,
        settings.drift_settle_seconds,
        settings.drift_detectors,
        settings.drift_incident_detector,
    )
    await monitor.tick()  # 기동 직후 빠진 창 채우기

    scheduler = AsyncIOScheduler(timezone="UTC")
    schedule(scheduler, monitor, settings)
    scheduler.start()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows 이벤트 루프는 미지원
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        scheduler.shutdown(wait=False)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(run(get_drift_settings()))
    except Exception:
        logger.exception("drift monitor stopped — windows are filled on the next start")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
