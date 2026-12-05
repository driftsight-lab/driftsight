"""라우터 공용 의존성 — DB 세션, 로그인 사용자, 조회 요청 한도.

로그인이 필요한 라우터는 `Depends(current_operator)` 하나로 401 처리와 조회 한도(api.md > 0.8,
사용자당 300회/분)를 함께 적용한다.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.console.auth.service import AuthService, Operator
from src.console.errors import ApiError
from src.console.ratelimit import SlidingWindowLimiter
from src.console.settings import SESSION_COOKIE


async def db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """요청 하나에 트랜잭션 하나. 정상 종료 시 커밋, 예외 시 롤백."""
    factory = request.app.state.factory()
    async with factory() as session, session.begin():
        yield session


DbSession = Annotated[AsyncSession, Depends(db_session)]


def auth_service(request: Request) -> AuthService:
    service: AuthService = request.app.state.auth_service
    return service


async def current_operator(
    request: Request,
    session: DbSession,
    service: Annotated[AuthService, Depends(auth_service)],
) -> Operator:
    operator = await service.authenticate(session, request.cookies.get(SESSION_COOKIE))
    if request.method == "GET":
        limiter: SlidingWindowLimiter = request.app.state.query_limiter
        key = str(operator.user_id)
        if not limiter.hit(key):
            raise ApiError("RATE_LIMITED", headers={"Retry-After": str(limiter.retry_after(key))})
    return operator


CurrentOperator = Annotated[Operator, Depends(current_operator)]
