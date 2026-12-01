"""트레이스 응답 조립 — api.md 3.2 미리보기·검색 이스케이프, 3.3 잘림 표시."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from src.console.traces.repository import TraceListRow, escape_like
from src.console.traces.service import list_item, truncated_flags
from src.shared.models import Span

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def test_escape_like_treats_wildcards_literally() -> None:
    assert escape_like("100%_a\\") == r"%100\%\_a\\%"


def test_list_item_shape() -> None:
    row = TraceListRow(
        "a" * 32,
        T0,
        "q",
        None,
        Decimal("0.5"),
        None,
        None,
        "none",
        Decimal("0.0015"),
        120,
        None,
        None,
        None,
    )

    item = list_item(row)

    assert item["startedAt"] == "2026-12-01T00:00:00Z"
    assert item["costUsd"] == 0.0015
    assert item["versions"] is None
    assert item["answerPreview"] is None


def _span(name: str, attrs: dict[str, object] | None) -> Span:
    return Span(
        span_id="c" * 16,
        name=name,
        kind="OTHER",
        attributes=attrs,
        started_at=T0,
        ended_at=T0 + timedelta(seconds=1),
        created_at=T0,
    )


def test_truncated_flags_from_span_attributes() -> None:
    spans = [
        _span("rag.request", {"app.content.question_truncated": True}),
        _span("rag.retrieve", {"app.content.contexts_truncated": True}),
        _span("gen_ai.chat", None),
    ]

    assert truncated_flags(spans) == {"question": True, "answer": False, "contexts": True}
