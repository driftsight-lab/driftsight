"""알림 설정 조회·저장·미리보기 — api.md > 7.2 · 7.3, policies.md > 3.6.

- 저장은 `versions`(kind=`notification`)와 `version_changes`(source=`console`)를 한 트랜잭션으로
  남기고, 같은 내용이면 이력을 만들지 않는다(erd.md > 7. 정합성 규칙 4)
- 미리보기는 Drift Monitor가 실제 발송에 쓰는 `build_payload`·`render`를 그대로 쓴다.
  외부 호출은 하지 않는다
"""

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.params import iso
from src.drift import repository as drift_repo
from src.drift.notifications import build_payload, dedup_key
from src.drift.notifier import render
from src.shared.models import Incident
from src.shared.models.enums import ChangeSource, DetectorName, QualityMetric, VersionKind
from src.shared.version_registry import latest_change, sync_versions
from src.shared.versioning import ConfigSnapshot, content_hash

SOURCE_PATH = "console:notification-settings"
CHANNEL = "slack"
FIELDS = ("channel", "enabled", "scoreThreshold", "costThresholdUsd", "cooldownMinutes")


@dataclass(frozen=True)
class NotificationDeps:
    """저장 이력이 없을 때의 기본 쿨다운, 알림 링크 기준 주소, Webhook 설정 여부."""

    default_cooldown_minutes: int
    console_public_url: str
    webhook_configured: bool


def defaults(deps: NotificationDeps) -> dict[str, Any]:
    return {
        "channel": CHANNEL,
        "enabled": True,
        "scoreThreshold": None,
        "costThresholdUsd": None,
        "cooldownMinutes": deps.default_cooldown_minutes,
    }


async def current_settings(session: AsyncSession, deps: NotificationDeps) -> dict[str, Any]:
    latest = await latest_change(session, VersionKind.NOTIFICATION)
    body = defaults(deps)
    meta: dict[str, Any] = {"versionId": None, "changedAt": None, "changedBy": None}
    if latest is not None:
        body.update({k: latest.config[k] for k in FIELDS if k in latest.config})
        meta = {
            "versionId": latest.version_id,
            "changedAt": iso(latest.changed_at),
            "changedBy": latest.actor,
        }
    return {**body, "webhookConfigured": deps.webhook_configured, **meta}


def snapshot(config: dict[str, Any]) -> ConfigSnapshot:
    raw = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    state = "on" if config["enabled"] else "off"
    return ConfigSnapshot(
        kind=VersionKind.NOTIFICATION,
        name=f"notification-{state}-c{config['cooldownMinutes']}",
        content_hash=content_hash(raw),
        source_path=SOURCE_PATH,
        config=config,
    )


async def save_settings(
    session: AsyncSession,
    config: dict[str, Any],
    *,
    actor: str,
    now: datetime,
    deps: NotificationDeps,
) -> dict[str, Any]:
    await sync_versions(
        session, [snapshot(config)], source=ChangeSource.CONSOLE, actor=actor, now=now
    )
    return await current_settings(session, deps)


def _example_notice(now: datetime) -> drift_repo.IncidentNotice:
    """인시던트가 하나도 없을 때 미리보기용 예시 값 (`sample: true`)."""
    return drift_repo.IncidentNotice(
        id=uuid.UUID(int=0),
        metric=QualityMetric.QUALITY_SCORE.value,
        detector_name=DetectorName.FIXED_THRESHOLD.value,
        status="RESOLVED",
        detected_at=now,
        window_start=now.replace(second=0, microsecond=0),
        mean_score=Decimal("0.79"),
        hallucination_rate=Decimal("0.16"),
        drift_score=Decimal("-0.14"),
        detector_config={"threshold": 0.3},
    )


EXAMPLE_CAUSE = {
    "label": "prompt: rag-qa-v1 → rag-qa-v1-terse",
    "evidence": "변경 직후 창부터 품질 점수 하락 (예시)",
}


async def preview(session: AsyncSession, deps: NotificationDeps, now: datetime) -> dict[str, Any]:
    settings = await current_settings(session, deps)
    latest = await session.execute(
        select(Incident.id, Incident.agent_result).order_by(Incident.detected_at.desc()).limit(1)
    )
    row = latest.first()
    notice = None if row is None else await drift_repo.incident_notice(session, row.id)
    cause: dict[str, Any] | None = EXAMPLE_CAUSE
    sample = notice is None
    if notice is None:
        notice = _example_notice(now)
    else:
        # 실제 발송과 같이 조사 결과 1순위 후보를 쓴다(drift/investigation.py)
        candidates = ((row.agent_result if row else None) or {}).get("candidates") or []
        cause = candidates[0] if candidates else None
    key = dedup_key(
        notice.metric, notice.detector_name, notice.detected_at, settings["cooldownMinutes"] * 60
    )
    payload = build_payload(notice, deps.console_public_url, key, cause)
    return {
        "title": payload["title"],
        "summary": payload["summary"],
        "causeCandidate": payload.get("cause_candidate"),
        "evidence": payload.get("evidence"),
        "consoleUrl": payload["console_url"],
        "rendered": render(payload)["text"],
        "sample": sample,
    }
