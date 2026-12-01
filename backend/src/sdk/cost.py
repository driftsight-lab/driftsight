"""단가표 기반 비용 계산 — interfaces.md > 5.7 CostCalculator (ADR-025). 구현은 다음 커밋."""

from collections.abc import Mapping
from typing import Any

from src.interfaces.types import TokenUsage


class TableCostCalculator:
    def __init__(self, version: str, config: Mapping[str, Any]) -> None:
        raise NotImplementedError

    @property
    def pricing_version(self) -> str:
        raise NotImplementedError

    def calculate(
        self,
        model: str,
        usage: TokenUsage,
        batch_api: bool = False,
        cached_input_tokens: int = 0,
    ) -> float:
        raise NotImplementedError
