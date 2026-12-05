"""콘솔 API 에러 응답 — api.md > 0.3 응답 형식 · 0.5 에러 코드 표.

에러 응답에는 내부 예외 메시지·SQL·경로를 싣지 않는다(policies.md > 6.3, test-plan 8.4-3).
분류용 예외 타입만 서버 로그에 남긴다.
"""

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

# 코드별 기본 상태·사용자 메시지 (api.md > 0.5)
_ERRORS: dict[str, tuple[int, str]] = {
    "INVALID_REQUEST": (400, "입력값을 확인해 주세요."),
    "INVALID_TIME_RANGE": (400, "조회 기간을 확인해 주세요."),
    "UNAUTHORIZED": (401, "로그인이 필요합니다."),
    "SESSION_EXPIRED": (401, "세션이 만료되었습니다. 다시 로그인해 주세요."),
    "SESSION_REVOKED": (401, "세션이 종료되었습니다. 다시 로그인해 주세요."),
    "FORBIDDEN": (403, "접근할 수 없습니다."),
    "NOT_FOUND": (404, "요청한 리소스가 없습니다."),
    "TRACE_NOT_FOUND": (404, "트레이스를 찾을 수 없습니다."),
    "VERSION_NOT_FOUND": (404, "버전을 찾을 수 없습니다."),
    "INJECTION_RUN_NOT_FOUND": (404, "주입 실험 회차를 찾을 수 없습니다."),
    "INCIDENT_NOT_FOUND": (404, "인시던트를 찾을 수 없습니다."),
    "INCIDENT_ALREADY_CLOSED": (409, "이미 종료된 인시던트입니다."),
    "INJECTION_ALREADY_RUNNING": (409, "이미 실행 중인 주입 실험이 있습니다."),
    "UNPROCESSABLE": (422, "처리할 수 없는 요청입니다."),
    "SCENARIO_NOT_FOUND": (422, "시나리오 정의 파일이 없습니다."),
    "INVALID_ROUTING_POLICY": (422, "임계값과 표본 비율은 0.0~1.0 사이여야 합니다."),
    "INVALID_NOTIFICATION_SETTINGS": (422, "알림 채널·임계값·쿨다운 값을 확인해 주세요."),
    "LOGIN_ATTEMPTS_EXCEEDED": (429, "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."),
    "RATE_LIMITED": (429, "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요."),
    "INTERNAL_ERROR": (500, "서버 오류가 발생했습니다."),
    "INJECTION_UNAVAILABLE": (503, "지금은 주입 실험을 실행할 수 없습니다."),
}


class ApiError(Exception):
    """서비스·라우터가 던지는 콘솔 API 오류. 상태 코드는 에러 코드 표에서 정한다."""

    def __init__(
        self,
        code: str,
        *,
        details: Sequence[Mapping[str, str]] = (),
        headers: Mapping[str, str] | None = None,
    ) -> None:
        if code not in _ERRORS:
            raise ValueError(f"unknown error code: {code}")
        super().__init__(code)
        self.code = code
        self.status, self.message = _ERRORS[code]
        self.details = [dict(d) for d in details]
        self.headers = dict(headers or {})


def error_response(error: ApiError) -> JSONResponse:
    body: dict[str, Any] = {
        "success": False,
        "error": {"code": error.code, "message": error.message, "details": error.details},
    }
    return JSONResponse(status_code=error.status, content=body, headers=error.headers)


def _field(loc: Sequence[Any]) -> str:
    # ("query", "from") → "from", ("body", "username") → "username"
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "cookie", "header")]
    return ".".join(parts) or "request"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # 입력값 원문(`input`)은 싣지 않는다 — 본문·비밀번호가 섞일 수 있다
        details = [{"field": _field(e.get("loc", ())), "reason": e["msg"]} for e in exc.errors()]
        return error_response(ApiError("INVALID_REQUEST", details=details))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return error_response(ApiError("NOT_FOUND"))
        if exc.status_code == 405:
            return error_response(ApiError("NOT_FOUND"))
        return error_response(ApiError("INVALID_REQUEST"))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "-")
        logger.error("console error %s request_id=%s", type(exc).__name__, request_id)
        # 처리되지 않은 예외는 요청 ID 미들웨어 바깥에서 응답되므로 여기서 헤더를 붙인다
        return error_response(ApiError("INTERNAL_ERROR", headers={"X-Request-Id": request_id}))
