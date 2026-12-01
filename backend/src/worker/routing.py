"""라우팅 정책 해석과 판정 단계 — policies.md > 3.2 (τ·r의 원본).

- 기동 시 환경 변수(`WORKER_ONNX_THRESHOLD`·`WORKER_SAMPLE_RATE`)가 초기값이다
- `version_changes`(kind=`routing`)가 있으면 가장 최근 변경이 가리키는 버전의 `config`가 우선한다
- 배치마다 현재 정책을 다시 읽어 콘솔 변경을 재기동 없이 반영한다
- 저장된 정책이 깨져 있으면 경고를 남기고 초기값으로 판정한다(검사는 멈추지 않는다)
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.interfaces.exceptions import RoutingConfigError
from src.interfaces.protocols import Router
from src.interfaces.types import DetectionResult, RoutingDecision
from src.shared.models import Version, VersionChange
from src.shared.models.enums import VersionKind
from src.worker.metrics import WorkerMetrics
from src.worker.router import check_policy

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RoutingPolicy:
    threshold: float  # τ
    sample_rate: float  # r
    version_id: int | None = None  # None이면 환경 변수 초기값

    def __post_init__(self) -> None:
        check_policy(self.threshold, self.sample_rate)


def policy_from_config(config: dict[str, Any], version_id: int) -> RoutingPolicy:
    """`versions.config` = `{"threshold": τ, "sample_rate": r}`."""
    try:
        return RoutingPolicy(float(config["threshold"]), float(config["sample_rate"]), version_id)
    except (KeyError, TypeError, ValueError) as exc:
        raise RoutingConfigError(f"routing version {version_id}: {exc!r}") from exc


async def latest_routing_config(session: AsyncSession) -> tuple[int, dict[str, Any]] | None:
    stmt = (
        select(Version.id, Version.config)
        .join(VersionChange, VersionChange.to_version_id == Version.id)
        .where(VersionChange.kind == VersionKind.ROUTING.value)
        .order_by(VersionChange.changed_at.desc(), VersionChange.id.desc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    return None if row is None else (row.id, dict(row.config or {}))


class RoutingStep:
    def __init__(
        self,
        router: Router,
        default: RoutingPolicy,
        metrics: WorkerMetrics | None = None,
        rng_seed: int | None = None,
    ) -> None:
        self._router = router
        self._default = default
        self._metrics = metrics or WorkerMetrics.create()
        self._rng_seed = rng_seed

    async def current_policy(self, session: AsyncSession) -> RoutingPolicy:
        found = await latest_routing_config(session)
        if found is None:
            return self._default
        try:
            return policy_from_config(found[1], found[0])
        except RoutingConfigError:
            logger.warning("invalid routing version %s — using env defaults", found[0])
            return self._default

    def decide(
        self, results: Sequence[DetectionResult], policy: RoutingPolicy
    ) -> list[RoutingDecision]:
        decisions = self._router.route(
            results, policy.threshold, policy.sample_rate, self._rng_seed
        )
        for d in decisions:
            self._metrics.routed.add(1, {"reason": d["reason"]})
        return decisions
