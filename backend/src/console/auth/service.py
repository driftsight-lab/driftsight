"""로그인·세션 검증·로그아웃 — api.md > 1. 인증, policies.md > 1.2.

세션 검증 조건: `token_hash` 일치 AND `expires_at > now()` AND `revoked_at IS NULL`.
조건별로 다른 에러 코드를 돌려 프론트가 만료·강제 로그아웃을 구분하게 한다(api.md > 0.5).
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.auth import repository
from src.console.auth.credentials import (
    burn_verification,
    new_session_token,
    token_hash,
    verify_password,
)
from src.console.errors import ApiError
from src.shared.db import utc_now


@dataclass(frozen=True)
class Operator:
    """로그인한 콘솔 사용자(`OPERATOR`, api.md > 0.7)."""

    user_id: uuid.UUID
    username: str
    display_name: str | None
    session_id: int
    expires_at: datetime


@dataclass(frozen=True)
class IssuedSession:
    token: str
    operator: Operator


@dataclass(frozen=True)
class AuthService:
    secret_key: str
    ttl: timedelta
    now: Callable[[], datetime] = utc_now

    async def login(
        self, session: AsyncSession, username: str, password: str, user_agent: str | None
    ) -> IssuedSession:
        """아이디 없음·비밀번호 불일치·비활성 계정을 구분하지 않고 `UNAUTHORIZED`."""
        user = await repository.find_user(session, username)
        if user is None:
            burn_verification(password)
            raise ApiError("UNAUTHORIZED")
        if not verify_password(user.password_hash, password) or user.disabled_at is not None:
            raise ApiError("UNAUTHORIZED")

        now = self.now()
        token = new_session_token()
        row = await repository.insert_session(
            session,
            user_id=user.id,
            token_hash=token_hash(token, self.secret_key),
            user_agent=user_agent,
            expires_at=now + self.ttl,
            now=now,
        )
        user.last_login_at = now
        return IssuedSession(
            token=token,
            operator=Operator(user.id, user.username, user.display_name, row.id, row.expires_at),
        )

    async def authenticate(self, session: AsyncSession, token: str | None) -> Operator:
        if not token:
            raise ApiError("UNAUTHORIZED")
        row = await repository.find_session(session, token_hash(token, self.secret_key))
        if row is None:
            raise ApiError("UNAUTHORIZED")
        if row.revoked_at is not None:
            raise ApiError("SESSION_REVOKED")
        if row.expires_at <= self.now():
            raise ApiError("SESSION_EXPIRED")
        user = await repository.get_user(session, row.user_id)
        if user is None or user.disabled_at is not None:
            # 비활성화는 세션 폐기와 함께 일어나지만, 어긋난 경우에도 막는다
            raise ApiError("SESSION_REVOKED")
        return Operator(user.id, user.username, user.display_name, row.id, row.expires_at)

    async def logout(self, session: AsyncSession, operator: Operator) -> None:
        await repository.revoke_session(session, operator.session_id, self.now())
