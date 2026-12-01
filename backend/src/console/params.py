"""조회 파라미터 공용 처리 — api.md > 0.1 (기간 `from`·`to`, UTC ISO 8601, 최대 90일)."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, Query

from src.console.errors import ApiError
from src.console.settings import MAX_RANGE


@dataclass(frozen=True)
class TimeRange:
    """`[start, end)` 반열린 구간. 시각대가 없으면 UTC로 본다."""

    start: datetime
    end: datetime


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def make_range(start: datetime, end: datetime) -> TimeRange:
    start, end = _utc(start), _utc(end)
    if start > end or end - start > MAX_RANGE:
        raise ApiError("INVALID_TIME_RANGE")
    return TimeRange(start, end)


def required_range(
    start: Annotated[datetime, Query(alias="from")],
    end: Annotated[datetime, Query(alias="to")],
) -> TimeRange:
    return make_range(start, end)


RequiredRange = Annotated[TimeRange, Depends(required_range)]


def iso(value: datetime | None) -> str | None:
    """API 응답 시각 표기 — UTC, `Z` 접미사."""
    if value is None:
        return None
    return _utc(value).isoformat().replace("+00:00", "Z")


def num(value: Decimal | float | int | None, digits: int = 6) -> float | None:
    """DB NUMERIC → JSON number. 비용은 6자리, 점수는 4자리로 반올림한다."""
    if value is None:
        return None
    return round(float(value), digits)


def parse_sort(sort: str | None, allowed: Iterable[str], default: str) -> tuple[str, bool]:
    """`sort=field,desc` → (field, 내림차순 여부). 기본은 `default` 내림차순(api.md > 0.1)."""
    if not sort:
        return default, True
    field, _, direction = sort.partition(",")
    direction = direction or "desc"
    if field not in set(allowed) or direction not in ("asc", "desc"):
        raise ApiError(
            "INVALID_REQUEST", details=[{"field": "sort", "reason": "허용되지 않는 정렬"}]
        )
    return field, direction == "desc"
