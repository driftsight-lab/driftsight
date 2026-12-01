"""성공 응답·페이징 형식 — api.md > 0.3 응답 형식 · 페이징 응답 표준."""

from collections.abc import Sequence
from typing import Any

from fastapi.responses import JSONResponse

MAX_PAGE_SIZE = 100  # api.md > 0.1 — size 기본 20, 최대 100


def ok(data: Any, *, message: str | None = None, status: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"success": True, "message": message, "data": data}
    )


def page(content: Sequence[Any], *, page: int, size: int, total: int) -> dict[str, Any]:
    return {
        "content": list(content),
        "page": page,
        "size": size,
        "totalElements": total,
        "hasNext": (page + 1) * size < total,
    }
