"""표시 레이어 점수 변환 — erd.md > 1. 설계 원칙(점수 방향).

- stage 1 점수: 0.0 = 근거 있음, 1.0 = 환각 의심 (높을수록 나쁨)
- stage 2 점수: 0.0 = 나쁨, 1.0 = 좋음 (높을수록 좋음)
- 품질 점수 = stage 2가 있으면 그 값, 없으면 `1 − stage 1`
"""

from decimal import Decimal

from src.shared.models.enums import EvalLabel

Score = Decimal | float


def quality_score(stage1: Score | None, stage2: Score | None) -> float | None:
    if stage2 is not None:
        return float(stage2)
    if stage1 is not None:
        return 1.0 - float(stage1)
    return None


def final_label(stage1_label: str | None, stage2_label: str | None) -> str | None:
    return stage2_label if stage2_label is not None else stage1_label


def is_hallucinated(stage1_label: str | None, stage2_label: str | None) -> bool:
    return final_label(stage1_label, stage2_label) == EvalLabel.HALLUCINATED.value


def ratio(part: int, whole: int) -> float | None:
    """표본 0건이면 `None` — 0으로 채우지 않는다(api.md > 2.2)."""
    return None if whole == 0 else part / whole
