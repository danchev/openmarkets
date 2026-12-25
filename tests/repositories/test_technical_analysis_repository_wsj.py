"""Both sources use the same local indicator definitions and warm-up."""

from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.indicators import TechnicalIndicatorRepository


@pytest.fixture
def price_sources(monkeypatch):
    dates = pd.date_range("2024-01-01", periods=45, tz="UTC")
    prices = [100 + i + (i % 3) for i in range(45)]
    frame = pd.DataFrame(
        {"Close": prices, "High": [p + 1 for p in prices], "Low": [p - 1 for p in prices]}, index=dates
    )
    ticker = Mock(return_value=SimpleNamespace(history=Mock(return_value=frame)))
    monkeypatch.setattr("yfinance.Ticker", ticker)
    fetch = Mock(
        return_value={
            "TimeInfo": {"Ticks": [int(date.timestamp() * 1000) for date in dates]},
            "Series": [
                {
                    "SeriesId": "s1",
                    "DataTypes": ["High", "Low", "Last"],
                    "DataPoints": [[value + 1, value - 1, value] for value in prices],
                }
            ],
        }
    )
    monkeypatch.setattr("openmarkets.providers.wsj.repositories.history.fetch_wsj_timeseries", fetch)
    return ticker, fetch


@pytest.mark.parametrize("indicator", ["sma", "ema", "rsi"])
def test_line_values_and_dates_are_source_invariant(price_sources, indicator):
    repository = TechnicalIndicatorRepository()
    yahoo = repository.get_line("AAPL", indicator, 5, source="yahoo")
    wsj = repository.get_line("AAPL", indicator, 5, source="wsj")
    assert yahoo.data_points == wsj.data_points
    assert yahoo.calculation == wsj.calculation
    assert yahoo.source == "yahoo" and wsj.source == "wsj"
    assert yahoo.adjustment == "yahoo_split_adjusted" and wsj.adjustment == "wsj_native"
    assert "indicators" not in price_sources[1].call_args.kwargs


def test_macd_values_and_warmup_are_source_invariant(price_sources):
    repository = TechnicalIndicatorRepository()
    yahoo = repository.get_macd("AAPL", source="yahoo")
    wsj = repository.get_macd("AAPL", source="wsj")
    assert yahoo.data_points == wsj.data_points
    assert len(yahoo.data_points) == 12  # 45 - (26+9-2)
    for point in yahoo.data_points:
        assert point.histogram == pytest.approx(point.macd - point.signal)


def test_bollinger_values_are_source_invariant(price_sources):
    repository = TechnicalIndicatorRepository()
    yahoo = repository.get_bollinger_bands("AAPL", source="yahoo")
    wsj = repository.get_bollinger_bands("AAPL", source="wsj")
    assert yahoo.data_points == wsj.data_points
    assert len(yahoo.data_points) == 26
    assert "population" in wsj.calculation


@pytest.mark.parametrize(
    "method,kwargs",
    [("get_line", {"indicator": name, "window": 5}) for name in ("sma", "ema", "rsi")]
    + [
        (name, {})
        for name in (
            "get_macd",
            "get_bollinger_bands",
            "get_technical_indicators",
            "get_volatility_metrics",
            "get_support_resistance_levels",
        )
    ],
)
def test_omitted_sources_follow_the_runtime_for_every_calculation(price_sources, method, kwargs):
    runtime = ProviderRuntime(session=Mock(), providers=frozenset({"wsj"}))
    try:
        repository = TechnicalIndicatorRepository(runtime=runtime)
        result = getattr(repository, method)("AAPL", **kwargs)
        assert (result["source"] if isinstance(result, dict) else result.source) == "wsj"
        price_sources[0].assert_not_called()
    finally:
        runtime.close()
