"""비용 계산 — test-plan.md > 8.1-2 (TDD). 단가는 테스트 전용 표로 고정해 계산식만 검증한다."""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from src.interfaces.exceptions import PricingNotFoundError
from src.interfaces.protocols import CostCalculator
from src.sdk.cost import TableCostCalculator
from src.shared.models.enums import VersionKind
from src.shared.versioning import load_snapshot

REPO = Path(__file__).resolve().parents[3]
TABLE = {
    "batch_discount": 0.5,
    "models": {
        "m-small": {"input": 1.00, "output": 5.00, "cache_read": 0.10},
        "m-odd": {"input": 0.30, "output": 1.25, "cache_read": 0.03},
    },
}


@pytest.fixture
def calc() -> TableCostCalculator:
    return TableCostCalculator("pricing-test", TABLE)


def _usage(inp: int, out: int) -> dict[str, int]:
    return {"input_tokens": inp, "output_tokens": out}


def test_satisfies_cost_calculator_protocol(calc: TableCostCalculator) -> None:
    assert isinstance(calc, CostCalculator)
    assert calc.pricing_version == "pricing-test"


def test_basic_cost_is_tokens_times_unit_price(calc: TableCostCalculator) -> None:
    # 입력 1000 × $1/M + 출력 200 × $5/M = 0.001 + 0.001
    assert calc.calculate("m-small", _usage(1000, 200)) == pytest.approx(0.002, abs=1e-12)


def test_batch_api_halves_cost(calc: TableCostCalculator) -> None:
    assert calc.calculate("m-small", _usage(1000, 200), batch_api=True) == pytest.approx(
        0.001, abs=1e-12
    )


def test_cached_input_tokens_use_cache_read_price(calc: TableCostCalculator) -> None:
    # 입력 1000 중 500은 캐시 적중: 500 × $1/M + 500 × $0.10/M + 출력 200 × $5/M
    cost = calc.calculate("m-small", _usage(1000, 200), cached_input_tokens=500)
    assert cost == pytest.approx(0.00155, abs=1e-12)


def test_batch_and_cache_discounts_combine(calc: TableCostCalculator) -> None:
    cost = calc.calculate("m-small", _usage(1000, 200), batch_api=True, cached_input_tokens=500)
    assert cost == pytest.approx(0.000775, abs=1e-12)


def test_unknown_model_raises_instead_of_zero(calc: TableCostCalculator) -> None:
    with pytest.raises(PricingNotFoundError):
        calc.calculate("not-in-table", _usage(10, 10))


@pytest.mark.parametrize(("inp", "out"), [(0, 0), (1, 0), (0, 1), (3, 7), (123_457, 98_765)])
def test_result_fits_numeric_12_6(calc: TableCostCalculator, inp: int, out: int) -> None:
    cost = calc.calculate("m-odd", _usage(inp, out))
    exact = (Decimal(inp) * Decimal("0.30") + Decimal(out) * Decimal("1.25")) / Decimal(1_000_000)

    assert cost >= 0.0
    assert Decimal(str(cost)) == exact.quantize(Decimal("0.000001"))
    assert cost < 10**6  # NUMERIC(12,6) 정수부 6자리


@pytest.mark.parametrize(
    ("usage", "cached"),
    [(_usage(-1, 0), 0), (_usage(0, -1), 0), (_usage(10, 0), -1), (_usage(10, 0), 11)],
)
def test_invalid_usage_rejected(
    calc: TableCostCalculator, usage: dict[str, int], cached: int
) -> None:
    with pytest.raises(ValueError):
        calc.calculate("m-small", usage, cached_input_tokens=cached)


@pytest.mark.parametrize(
    "config",
    [
        {"models": {}},
        {"batch_discount": 0.5},
        {"batch_discount": 1.5, "models": {"m": {"input": 1, "output": 1, "cache_read": 0}}},
        {"batch_discount": 0.5, "models": {"m": {"input": 1, "output": 1}}},
        {"batch_discount": 0.5, "models": {"m": {"input": -1, "output": 1, "cache_read": 0}}},
    ],
)
def test_malformed_table_rejected(config: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        TableCostCalculator("bad", config)


def test_repo_pricing_table_covers_generation_model() -> None:
    # configs/pricing/ 단가표가 RAG 생성 모델(configs/models/rag-gen-v1.yaml)을 포함해야 한다
    table = yaml.safe_load((REPO / "configs/pricing/anthropic-v1.yaml").read_text("utf-8"))
    gen = yaml.safe_load((REPO / "configs/models/rag-gen-v1.yaml").read_text("utf-8"))
    calc = TableCostCalculator("anthropic-v1", table)

    assert calc.calculate(gen["model"], _usage(1000, 200)) > 0


def test_repo_pricing_table_is_versioned_as_pricing() -> None:
    snap = load_snapshot(REPO / "configs/pricing/anthropic-v1.yaml", root=REPO)

    assert snap.kind == VersionKind.PRICING
    assert snap.name == "anthropic-v1"
