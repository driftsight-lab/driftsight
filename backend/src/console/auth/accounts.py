"""시드 계정 생성·갱신과 비활성화 — policies.md > 1.1 회원 정책 · 1.2 강제 로그아웃.

회원가입이 없으므로 계정은 이 함수들로만 만든다. 각 함수는 호출자가 연 트랜잭션 안에서 돈다.
"""

import enum
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from src.console.auth import repository
from src.console.auth.credentials import (
    PASSWORD_MIN_LENGTH,
    USERNAME_PATTERN,
    hash_password,
    verify_password,
)


class SeedResult(enum.StrEnum):
    CREATED = "created"
    PASSWORD_CHANGED = "password_changed"
    UNCHANGED = "unchanged"


def validate_credentials(username: str, password: str) -> None:
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError("username must be 3-50 chars of [a-z0-9_]")
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"password must be at least {PASSWORD_MIN_LENGTH} chars")


async def upsert_account(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    display_name: str | None,
    now: datetime,
) -> SeedResult:
    """없으면 만들고, 비밀번호가 바뀌었으면 해시를 갱신하고 전체 세션을 폐기한다."""
    validate_credentials(username, password)
    user = await repository.find_user(session, username)
    if user is None:
        await repository.insert_user(
            session,
            username=username,
            password_hash=hash_password(password),
            display_name=display_name,
            now=now,
        )
        return SeedResult.CREATED
    if verify_password(user.password_hash, password):
        return SeedResult.UNCHANGED
    user.password_hash = hash_password(password)
    user.updated_at = now
    await repository.revoke_user_sessions(session, user.id, now)
    return SeedResult.PASSWORD_CHANGED


async def disable_account(session: AsyncSession, *, username: str, now: datetime) -> int:
    """`disabled_at`을 기록하고 같은 트랜잭션에서 전체 세션을 폐기한다(test-plan 8.2-12 B).

    폐기한 세션 수를 돌려준다. 계정이 없으면 `LookupError`.
    """
    user = await repository.find_user(session, username)
    if user is None:
        raise LookupError(username)
    if user.disabled_at is None:
        user.disabled_at = now
        user.updated_at = now
    return await repository.revoke_user_sessions(session, user.id, now)
