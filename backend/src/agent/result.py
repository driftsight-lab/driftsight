"""조사 결과(`incidents.agent_result`) 구조와 규칙 기반 폴백 — erd.md `incidents` 비고 · 정책 3.5.

에이전트 결론과 폴백이 같은 구조를 쓴다. 후보의 `change_id`는 조사 범위 안의 변경만 허용하고
`label`은 그 변경 행에서 만든다. 규칙 기반 결과는 감지 시각 이전의 가장 최근 변경 1건이다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.scope import InvestigationScope
from src.console.params import iso
from src.console.versions.repository import ChangeDetailRow, list_changes
from src.shared.models.enums import VersionKind

MAX_CANDIDATES = 5
MAX_EVIDENCE_TRACES = 10


class FallbackReason(StrEnum):
    MAX_CALLS = "max_calls"
    MAX_TOKENS = "max_tokens"
    BUDGET = "budget"
    INVALID_CONCLUSION = "invalid_conclusion"
    LLM_ERROR = "llm_error"
    AGENT_UNAVAILABLE = "agent_unavailable"
    TIMEOUT = "timeout"


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def body(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


def change_label(change: ChangeDetailRow) -> str:
    if change.from_name is None:
        return f"{change.kind}: {change.to_name}"
    return f"{change.kind}: {change.from_name} → {change.to_name}"


# 품질 지표에 영향을 주지 않는 변경 — 원인 후보에서 제외한다(policies.md > 3.3)
NON_CAUSE_KINDS = frozenset({VersionKind.NOTIFICATION.value})


async def scope_changes(session: AsyncSession, scope: InvestigationScope) -> list[ChangeDetailRow]:
    """조사 범위 안의 원인 후보가 될 수 있는 변경 이력(최신순). 후보 검증과 폴백의 기준 목록이다."""
    changes = await list_changes(session, scope.window, None, None)
    return [c for c in changes if c.kind not in NON_CAUSE_KINDS]


def build_result(
    candidates: Sequence[dict[str, Any]],
    *,
    summary: str,
    estimated_start_at: datetime | None,
    fallback_reason: FallbackReason | None,
    usage: Usage,
) -> dict[str, Any]:
    return {
        "candidates": [{**c, "rank": i} for i, c in enumerate(candidates, start=1)],
        "summary": summary,
        "estimated_start_at": iso(estimated_start_at),
        "fallback_reason": fallback_reason.value if fallback_reason else None,
        "usage": usage.body(),
    }


def rule_based(
    changes: Sequence[ChangeDetailRow],
    *,
    detected_at: datetime,
    reason: FallbackReason,
    usage: Usage | None = None,
) -> dict[str, Any]:
    """감지 시각 이전의 가장 최근 변경을 1순위로 지목한다. 없으면 후보 없이 끝난다."""
    before = [c for c in changes if c.changed_at <= detected_at]
    latest = max(before, key=lambda c: (c.changed_at, c.id), default=None)
    candidates: list[dict[str, Any]] = []
    if latest is not None:
        candidates.append(
            {
                "change_id": latest.id,
                "label": change_label(latest),
                "confidence": None,
                "evidence": f"규칙 기반: 감지 직전 가장 최근 변경 ({iso(latest.changed_at)})",
                "evidence_trace_ids": [],
            }
        )
    summary = f"규칙 기반 결과 — {reason.value}. " + (
        "감지 직전 변경을 1순위로 지목했다." if latest else "조사 범위 안에 변경이 없다."
    )
    return build_result(
        candidates,
        summary=summary,
        estimated_start_at=None,
        fallback_reason=reason,
        usage=usage or Usage(),
    )


def top1_change_id(result: dict[str, Any]) -> int | None:
    """`top1_version_change_id`는 항상 1순위 후보와 같다(erd.md 7장)."""
    candidates = result.get("candidates") or []
    return int(candidates[0]["change_id"]) if candidates else None
