"""Financial dates and required values must retain their declared meaning."""

from datetime import date, datetime, timezone

import pandas as pd
import pytest
from pydantic import ValidationError

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.core.provider import decode_model
from openmarkets.providers.sec.client import decode_sec_concept
from openmarkets.schemas.common import optional_datetime
from openmarkets.schemas.history import PriceBar
from openmarkets.schemas.sec import SECXBRLFactObservation


@pytest.mark.parametrize("field", ["end", "start", "filed"])
@pytest.mark.parametrize(
    "invalid", ["not-a-date", "2024-02-30", "2023-02-29", "20240101", "2024-01-01T12:00:00Z", 1704067200, True]
)
def test_accounting_dates_reject_invalid_calendar_dates_and_coercion(field, invalid):
    with pytest.raises(ProviderContractError):
        decode_sec_concept({"units": {"USD": [{"end": "2024-12-31", "val": 0, field: invalid}]}})


@pytest.mark.parametrize("invalid", [True, False, "12", None, float("nan"), float("inf"), float("-inf")])
def test_required_reported_values_reject_coercion_and_nonfinite_numbers(invalid):
    with pytest.raises(ProviderContractError):
        decode_sec_concept({"units": {"USD": [{"end": "2024-12-31", "val": invalid}]}})


@pytest.mark.parametrize("value", [0, -3, 1.25, 2**60 + 1])
def test_valid_values_preserve_precision_and_optional_absence(value):
    result = SECXBRLFactObservation(end="2024-02-29", val=value)
    assert result.val == value
    assert type(result.val) is type(value)
    assert result.start is None and result.filed is None
    assert result.model_dump()["end"] == "2024-02-29"


@pytest.mark.parametrize(
    "invalid", ["123456", "1704067200", "20240101", "2024-02-30", "2024-01-01X12:00:00", True, 1704067200, None, pd.NaT]
)
def test_price_dates_never_fabricate_epochs_or_accept_missing_dates(invalid):
    with pytest.raises(ProviderContractError):
        decode_model(PriceBar, {"date": invalid, "close": 100}, "history observation")


@pytest.mark.parametrize(
    "value",
    [date(2024, 2, 29), datetime(2024, 2, 29), "2024-02-29", "2024-02-29T12:30:00Z", "2024-02-29 12:30:00+02:00"],
)
def test_valid_observation_dates_and_offsets_are_preserved(value):
    result = PriceBar(date=value, close=0)
    expected = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(expected, datetime):
        expected = datetime.combine(expected, datetime.min.time())
    assert result.date == expected
    assert result.date.utcoffset() == expected.utcoffset()


def test_direct_model_validation_and_explicit_unix_time_contracts_remain_distinct():
    with pytest.raises(ValidationError):
        PriceBar(date="123456")
    assert optional_datetime(1704067200) == datetime(2024, 1, 1, tzinfo=timezone.utc)
    assert optional_datetime("1704067200") == datetime(2024, 1, 1, tzinfo=timezone.utc)
