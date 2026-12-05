"""알림 설정 API — api.md > 7.1 조회 · 7.2 저장 · 7.3 미리보기."""

import math
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.console.deps import CurrentOperator, DbSession
from src.console.errors import ApiError
from src.console.notifications import service
from src.console.notifications.service import NotificationDeps
from src.console.ratelimit import SlidingWindowLimiter
from src.console.responses import ok
from src.shared.db import utc_now

router = APIRouter(prefix="/api/v1/notification-settings")

COOLDOWN_MIN, COOLDOWN_MAX = 5, 1440  # api.md > 7.2 — 쿨다운 ≥ 판정 창(policies.md > 2.2)
DEFAULT_COOLDOWN = 30


class SettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: str
    enabled: bool
    score_threshold: float | None = Field(default=None, alias="scoreThreshold")
    cost_threshold_usd: float | None = Field(default=None, alias="costThresholdUsd")
    cooldown_minutes: int = Field(default=DEFAULT_COOLDOWN, alias="cooldownMinutes")

    def to_config(self) -> dict[str, Any]:
        score, cost = self.score_threshold, self.cost_threshold_usd
        valid = (
            self.channel == service.CHANNEL
            and (score is None or (math.isfinite(score) and 0.0 <= score <= 1.0))
            and (cost is None or (math.isfinite(cost) and cost >= 0.0))
            and COOLDOWN_MIN <= self.cooldown_minutes <= COOLDOWN_MAX
        )
        if not valid:
            raise ApiError("INVALID_NOTIFICATION_SETTINGS")
        return {
            "channel": self.channel,
            "enabled": self.enabled,
            "scoreThreshold": score,
            "costThresholdUsd": cost,
            "cooldownMinutes": self.cooldown_minutes,
        }


def _deps(request: Request) -> NotificationDeps:
    deps: NotificationDeps = request.app.state.notification
    return deps


@router.get("")
async def get_settings(_: CurrentOperator, session: DbSession, request: Request) -> JSONResponse:
    return ok(await service.current_settings(session, _deps(request)))


@router.put("")
async def put_settings(
    operator: CurrentOperator, session: DbSession, request: Request, body: SettingsRequest
) -> JSONResponse:
    saved = await service.save_settings(
        session, body.to_config(), actor=operator.username, now=utc_now(), deps=_deps(request)
    )
    return ok(saved)


@router.post("/preview")
async def post_preview(
    operator: CurrentOperator, session: DbSession, request: Request
) -> JSONResponse:
    # api.md > 0.8 — 미리보기 사용자당 20회/분
    limiter: SlidingWindowLimiter = request.app.state.preview_limiter
    key = str(operator.user_id)
    if not limiter.hit(key):
        raise ApiError("RATE_LIMITED", headers={"Retry-After": str(limiter.retry_after(key))})
    return ok(await service.preview(session, _deps(request), utc_now()))
