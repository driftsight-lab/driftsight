"""라우팅 정책 조회·적용 — api.md > 6.1.1 · 6.3, policies.md > 3.2 · 3.3.

- 적용은 저장 시점에 버전·변경 이력을 한 트랜잭션으로 남긴다(SDD 미결정 S-2 결정)
- 같은 내용(해시)을 다시 적용하면 새 버전·이력을 만들지 않는다(8.2-6)
"""

import json
import logging
import math
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.errors import ApiError
from src.console.params import TimeRange, iso
from src.console.routing import repository
from src.console.routing.simulation import simulate
from src.shared.models.enums import ChangeSource, VersionKind
from src.shared.version_registry import sync_versions
from src.shared.versioning import ConfigSnapshot, content_hash

logger = logging.getLogger(__name__)

SOURCE_PATH = "console:routing-policy"


def check_value(value: float) -> float:
    if not (math.isfinite(value) and 0.0 <= value <= 1.0):
        raise ApiError("INVALID_ROUTING_POLICY")
    return value


async def current_policy(
    session: AsyncSession, default_threshold: float, default_sample_rate: float
) -> dict[str, Any]:
    latest = await repository.latest_routing(session)
    if latest is not None:
        try:
            threshold = check_value(float(latest.config["threshold"]))
            sample_rate = check_value(float(latest.config["sample_rate"]))
        except (KeyError, TypeError, ValueError, ApiError):
            # 워커와 같이 깨진 정책은 초기값으로 본다(policies.md > 3.2)
            logger.warning("invalid routing version %s — reporting env defaults", latest.version_id)
        else:
            return {
                "threshold": threshold,
                "sampleRate": sample_rate,
                "versionId": latest.version_id,
                "source": latest.source,
                "changedAt": iso(latest.changed_at),
                "changedBy": latest.actor,
            }
    return {
        "threshold": default_threshold,
        "sampleRate": default_sample_rate,
        "versionId": None,
        "source": "default",
        "changedAt": None,
        "changedBy": None,
    }


def snapshot(threshold: float, sample_rate: float) -> ConfigSnapshot:
    config = {"threshold": threshold, "sample_rate": sample_rate}
    raw = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    return ConfigSnapshot(
        kind=VersionKind.ROUTING,
        name=f"routing-t{threshold:g}-r{sample_rate:g}",
        content_hash=content_hash(raw),
        source_path=SOURCE_PATH,
        config=config,
    )


async def apply_policy(
    session: AsyncSession,
    threshold: float,
    sample_rate: float,
    *,
    actor: str,
    note: str | None,
    now: datetime,
    default_threshold: float,
    default_sample_rate: float,
) -> dict[str, Any]:
    snap = snapshot(check_value(threshold), check_value(sample_rate))
    await sync_versions(session, [snap], source=ChangeSource.CONSOLE, actor=actor, now=now)
    # note는 저장 컬럼이 없어 로그에만 남긴다(api.md > 6.3)
    logger.info("routing policy %s applied by %s note=%r", snap.name, actor, note)
    return await current_policy(session, default_threshold, default_sample_rate)


async def simulation(
    session: AsyncSession,
    window: TimeRange,
    thresholds: Sequence[float],
    sample_rates: Sequence[float],
) -> dict[str, Any]:
    rows = await repository.simulation_rows(session, window)
    return simulate(rows, thresholds, sample_rates)
