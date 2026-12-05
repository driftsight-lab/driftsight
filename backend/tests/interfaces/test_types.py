"""공유 타입·예외 — 2.2 Enum이 erd.md > 8 코드값과 같고 6장 재시도 분류를 지키는지."""

from enum import StrEnum

import pytest

from src.interfaces import exceptions as exc
from src.interfaces.types import (
    DriftDetectorName,
    DriftMetric,
    EvalLabel,
    NotificationChannel,
    RoutedReason,
)
from src.shared.models import enums as db


@pytest.mark.parametrize(
    ("contract", "column"),
    [
        (RoutedReason, db.RoutedReason),
        (EvalLabel, db.EvalLabel),
        (DriftMetric, db.QualityMetric),
        (DriftDetectorName, db.DetectorName),
        (NotificationChannel, db.NotificationChannel),
    ],
)
def test_contract_enums_match_db_code_values(
    contract: type[StrEnum], column: type[StrEnum]
) -> None:
    assert [m.value for m in contract] == [m.value for m in column]


RETRYABLE = {
    exc.DetectorLoadError: True,
    exc.DetectorInputError: False,
    exc.DetectorInferenceError: True,
    exc.EmbeddingError: True,
    exc.RoutingConfigError: False,
    exc.DriftConfigError: False,
    exc.DriftInputError: False,
    exc.LLMRateLimitError: True,
    exc.LLMTransientError: True,
    exc.LLMPermanentError: False,
    exc.BudgetExceededError: False,
    exc.JudgeParseError: True,
    exc.PricingNotFoundError: False,
    exc.NotificationTransientError: True,
    exc.NotificationPermanentError: False,
}


@pytest.mark.parametrize(("error", "retryable"), RETRYABLE.items())
def test_exception_retry_classification(error: type[exc.PlatformError], retryable: bool) -> None:
    assert issubclass(error, exc.PlatformError)
    assert error.retryable is retryable
    assert error("x").retryable is retryable


def test_every_contract_exception_is_classified() -> None:
    defined = {
        obj
        for obj in vars(exc).values()
        if isinstance(obj, type) and issubclass(obj, exc.PlatformError)
    }
    assert defined - {exc.PlatformError} == set(RETRYABLE)
