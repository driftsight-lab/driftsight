"""사용자·세션 repository — erd.md > 5.6 계정 도메인."""

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import User, UserSession


async def find_user(session: AsyncSession, username: str) -> User | None:
    result = await session.execute(select(User).where(User.username == username))
    return result.scalar_one_or_none()


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


async def insert_user(
    session: AsyncSession,
    *,
    username: str,
    password_hash: str,
    display_name: str | None,
    now: datetime,
) -> User:
    user = User(
        id=uuid.uuid4(),
        username=username,
        password_hash=password_hash,
        display_name=display_name,
        created_at=now,
    )
    session.add(user)
    await session.flush()
    return user


async def insert_session(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    token_hash: str,
    user_agent: str | None,
    expires_at: datetime,
    now: datetime,
) -> UserSession:
    row = UserSession(
        user_id=user_id,
        token_hash=token_hash,
        user_agent=user_agent[:300] if user_agent else None,
        expires_at=expires_at,
        created_at=now,
    )
    session.add(row)
    await session.flush()
    return row


async def find_session(session: AsyncSession, token_hash: str) -> UserSession | None:
    result = await session.execute(select(UserSession).where(UserSession.token_hash == token_hash))
    return result.scalar_one_or_none()


async def revoke_session(session: AsyncSession, session_id: int, now: datetime) -> None:
    await session.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def revoke_user_sessions(session: AsyncSession, user_id: uuid.UUID, now: datetime) -> int:
    """사용자의 열린 세션을 모두 폐기한다(policies.md > 1.2 강제 로그아웃)."""
    result = await session.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    return int(getattr(result, "rowcount", 0) or 0)
