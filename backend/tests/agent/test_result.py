"""규칙 기반 폴백과 결과 구조 — policies.md 3.5 · erd.md `incidents` 비고."""

from datetime import UTC, datetime, timedelta

from src.agent.result import FallbackReason, Usage, build_result, rule_based, top1_change_id
from src.console.versions.repository import ChangeDetailRow

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def change(
    cid: int, at: datetime, *, kind: str = "prompt", frm: str | None = "v1"
) -> ChangeDetailRow:
    return ChangeDetailRow(
        id=cid,
        kind=kind,
        source="injection",
        from_id=1 if frm else None,
        from_name=frm,
        to_id=2,
        to_name="v2",
        git_commit=None,
        actor=None,
        changed_at=at,
    )


def test_rule_based_picks_latest_change_before_detection() -> None:
    changes = [
        change(3, T0 + timedelta(minutes=20)),  # 감지 뒤 — 제외
        change(2, T0 - timedelta(minutes=5), kind="model", frm=None),
        change(1, T0 - timedelta(hours=2)),
    ]
    result = rule_based(changes, detected_at=T0, reason=FallbackReason.MAX_CALLS)
    assert top1_change_id(result) == 2
    (first,) = result["candidates"]
    assert first["rank"] == 1 and first["label"] == "model: v2" and first["confidence"] is None
    assert result["fallback_reason"] == "max_calls"
    assert result["usage"] == {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def test_rule_based_without_changes_has_no_candidate() -> None:
    result = rule_based(
        [change(1, T0 + timedelta(minutes=1))], detected_at=T0, reason=FallbackReason.TIMEOUT
    )
    assert result["candidates"] == [] and top1_change_id(result) is None
    assert "변경이 없다" in result["summary"]


def test_build_result_ranks_in_order_and_keeps_usage() -> None:
    usage = Usage(calls=3, input_tokens=100, output_tokens=20, cost_usd=0.0012346)
    result = build_result(
        [{"change_id": 9}, {"change_id": 4}],
        summary="s",
        estimated_start_at=T0,
        fallback_reason=None,
        usage=usage,
    )
    assert [(c["rank"], c["change_id"]) for c in result["candidates"]] == [(1, 9), (2, 4)]
    assert result["estimated_start_at"] == "2026-12-01T09:00:00Z"
    assert result["fallback_reason"] is None and result["usage"]["cost_usd"] == 0.001235
    assert usage.tokens == 120
