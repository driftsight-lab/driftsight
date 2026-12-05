"""인증 API — api.md > 1.2 로그인 · 1.3 로그아웃 · 1.4 현재 사용자 조회."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.console.auth.credentials import PASSWORD_MIN_LENGTH
from src.console.auth.service import AuthService, Operator
from src.console.deps import CurrentOperator, DbSession, auth_service
from src.console.errors import ApiError
from src.console.ratelimit import LoginLockout
from src.console.responses import ok
from src.console.settings import SESSION_COOKIE

router = APIRouter(prefix="/api/v1/auth")


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=1024)


def _operator_body(operator: Operator) -> dict[str, Any]:
    return {
        "userId": str(operator.user_id),
        "username": operator.username,
        "displayName": operator.display_name,
        "expiresAt": operator.expires_at.isoformat().replace("+00:00", "Z"),
    }


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    session: DbSession,
    service: Annotated[AuthService, Depends(auth_service)],
) -> JSONResponse:
    lockout: LoginLockout = request.app.state.login_lockout
    client = request.client.host if request.client else "-"
    key = f"{body.username}|{client}"
    if remaining := lockout.locked_for(key):
        raise ApiError("LOGIN_ATTEMPTS_EXCEEDED", headers={"Retry-After": str(remaining)})
    try:
        issued = await service.login(
            session, body.username, body.password, request.headers.get("user-agent")
        )
    except ApiError:
        lockout.fail(key)
        raise
    lockout.succeed(key)

    response = ok(_operator_body(issued.operator), message="로그인되었습니다.")
    response.set_cookie(
        SESSION_COOKIE,
        issued.token,
        max_age=int(service.ttl.total_seconds()),
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


@router.post("/logout")
async def logout(
    operator: CurrentOperator,
    session: DbSession,
    service: Annotated[AuthService, Depends(auth_service)],
) -> JSONResponse:
    await service.logout(session, operator)
    response = ok(None, message="로그아웃되었습니다.")
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=True, samesite="lax")
    return response


@router.get("/me")
async def me(operator: CurrentOperator) -> JSONResponse:
    return ok(_operator_body(operator))
