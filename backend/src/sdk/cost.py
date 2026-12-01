"""단가표 기반 비용 계산 — interfaces.md > 5.7 CostCalculator (ADR-025, policies.md > 3.8).

- 단가표 원본은 `configs/pricing/*.yaml`(USD / 1M tokens). 파일 하나가 `kind='pricing'` 버전 1개다.
- 단가표에 없는 모델은 0이 아니라 `PricingNotFoundError` — 0으로 두면 절감률이 부풀려진다.
- `cached_input_tokens`는 `usage.input_tokens`에 포함된 캐시 읽기분이며 캐시 읽기 단가를 쓴다.
- Batch API는 `batch_discount`(0.5 = 50% 할인)를 곱한다.
- 결과는 소수점 6자리 반올림(`NUMERIC(12,6)`), 계산은 Decimal로 해 부동소수 오차를 없앤다.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from src.interfaces.exceptions import PricingNotFoundError
from src.interfaces.types import TokenUsage

PER_TOKENS = Decimal(1_000_000)
USD_QUANTUM = Decimal("0.000001")


@dataclass(frozen=True)
class ModelPrice:
    """모델 1개의 1M 토큰당 단가(USD)."""

    input: Decimal
    output: Decimal
    cache_read: Decimal


def _price(value: object, field: str) -> Decimal:
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"pricing: {field} is not a number") from exc
    if not price.is_finite() or price < 0:
        raise ValueError(f"pricing: {field} must be >= 0")
    return price


def _parse_models(raw: object) -> dict[str, ModelPrice]:
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError("pricing: 'models' must be a non-empty mapping")
    models: dict[str, ModelPrice] = {}
    for name, entry in raw.items():
        if not isinstance(entry, Mapping) or not {"input", "output", "cache_read"} <= set(entry):
            raise ValueError(f"pricing: {name} needs input, output, cache_read")
        models[str(name)] = ModelPrice(
            input=_price(entry["input"], f"{name}.input"),
            output=_price(entry["output"], f"{name}.output"),
            cache_read=_price(entry["cache_read"], f"{name}.cache_read"),
        )
    return models


class TableCostCalculator:
    """`configs/pricing/` 단가표 1개로 비용을 계산한다. 버전 이름은 단가표 파일 이름."""

    def __init__(self, version: str, config: Mapping[str, Any]) -> None:
        if "batch_discount" not in config:
            raise ValueError("pricing: 'batch_discount' is required")
        discount = _price(config["batch_discount"], "batch_discount")
        if discount > 1:
            raise ValueError("pricing: batch_discount must be within 0..1")
        self._version = version
        self._batch_discount = discount
        self._models = _parse_models(config.get("models"))

    @property
    def pricing_version(self) -> str:
        return self._version

    def calculate(
        self,
        model: str,
        usage: TokenUsage,
        batch_api: bool = False,
        cached_input_tokens: int = 0,
    ) -> float:
        price = self._models.get(model)
        if price is None:
            raise PricingNotFoundError(f"no price for model {model!r} in {self._version}")
        inp, out = usage["input_tokens"], usage["output_tokens"]
        if inp < 0 or out < 0 or cached_input_tokens < 0:
            raise ValueError("token counts must be >= 0")
        if cached_input_tokens > inp:
            raise ValueError("cached_input_tokens must not exceed input_tokens")
        cost = (
            Decimal(inp - cached_input_tokens) * price.input
            + Decimal(cached_input_tokens) * price.cache_read
            + Decimal(out) * price.output
        ) / PER_TOKENS
        if batch_api:
            cost *= self._batch_discount
        return float(cost.quantize(USD_QUANTUM, rounding=ROUND_HALF_UP))
