"""Calculations consume history without knowing its transport implementation."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openmarkets.core.exceptions import ProviderUnavailableError
from openmarkets.repositories.indicators import TechnicalIndicatorRepository
from openmarkets.schemas.history import PriceBar, PriceHistory


def history(period="1mo"):
    return PriceHistory(
        symbol="AAPL",
        source="wsj",
        adjustment="wsj_native",
        period=period,
        interval="1d",
        extended_hours=False,
        data_points=[
            PriceBar(
                date=datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=i),
                close=price,
                high=price + 1,
                low=price - 1,
            )
            for i, price in enumerate([10.0, 20.0, 30.0, 40.0])
        ],
    )


def test_calculation_uses_an_injected_reader_with_no_resource_interface():
    reader = SimpleNamespace(get_history=Mock(return_value=history()))
    repository = TechnicalIndicatorRepository(history_reader=reader)
    result = repository.get_line("AAPL", "sma", 3, period="1mo")
    assert [point.value for point in result.data_points] == [20, 30]
    assert result.source == "wsj"
    assert result.adjustment == "wsj_native"
    reader.get_history.assert_called_once_with("AAPL", "1mo", "1d", source=None, extended_hours=False, adjusted=False)
    with pytest.raises(AttributeError):
        repository.history_reader = SimpleNamespace()


def test_summary_pins_the_resolved_source_for_the_second_history_request():
    reader = SimpleNamespace(get_history=Mock(side_effect=[history(), history("1y")]))
    TechnicalIndicatorRepository(history_reader=reader).get_technical_indicators("AAPL", period="1mo")
    assert reader.get_history.call_args_list[0].kwargs["source"] is None
    assert reader.get_history.call_args_list[1].kwargs["source"] == "wsj"


def test_reader_failure_propagates_without_retry_or_source_substitution():
    failure = ProviderUnavailableError("unavailable")
    reader = SimpleNamespace(get_history=Mock(side_effect=failure))
    with pytest.raises(ProviderUnavailableError) as caught:
        TechnicalIndicatorRepository(history_reader=reader).get_line("AAPL", "sma", 3)
    assert caught.value is failure
    reader.get_history.assert_called_once()
