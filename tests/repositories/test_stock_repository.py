"""Unit tests for YFinanceStockRepository."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import pytest
from pydantic import BaseModel

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.schemas.stock import (
    CorporateActions,
    NewsItem,
    StockDividends,
    StockFastInfo,
    StockHistory,
    StockInfo,
    StockInfo_v2,
    StockSplit,
    ValuationMeasuresEntry,
)


def test_get_fast_info_returns_model(stock_repository, stock_ticker, patch_yf, stock_fast_info_payload):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.fast_info = stock_fast_info_payload

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_fast_info(stock_ticker)
    assert isinstance(result, StockFastInfo)
    assert result.currency == "USD"


def test_get_info_returns_model(stock_repository, stock_ticker, patch_yf):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.info = {"currency": "USD", "marketCap": 2_000_000_000}

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_info(stock_ticker)
    assert isinstance(result, StockInfo)
    assert result.currency == "USD"


def test_get_curated_info_returns_model(stock_repository, stock_ticker, patch_yf):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.info = {"symbol": "AAPL", "shortName": "Apple Inc.", "currentPrice": 150.0}

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_curated_info(stock_ticker)
    assert isinstance(result, StockInfo_v2)
    assert result.symbol == "AAPL"


def test_get_fast_info_raises_invalid_symbol_error(stock_repository, patch_yf):
    from openmarkets.core.exceptions import DataUnavailableError

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.fast_info = {}

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    with pytest.raises(DataUnavailableError):
        stock_repository.get_fast_info("INVALID")


def test_get_history_returns_models(stock_repository, stock_ticker, patch_yf, ohlcv_history_factory):
    dataframe = ohlcv_history_factory(
        [
            {
                "Date": datetime(2023, 1, 1),
                "Open": 100.0,
                "High": 110.0,
                "Low": 90.0,
                "Close": 105.0,
                "Volume": 1000,
                "Dividends": 0.5,
                "Stock Splits": 0,
            }
        ]
    )

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            pass

        def history(self, period="1y", interval="1d", **kwargs) -> pd.DataFrame:
            return dataframe

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_history(stock_ticker)
    assert isinstance(result, list)
    assert isinstance(result[0], StockHistory)


def test_get_history_with_datetime_column_intraday(stock_repository, stock_ticker, patch_yf, ohlcv_history_factory):
    """Test that get_history handles 'Datetime' column from intraday data."""
    dataframe = ohlcv_history_factory(
        [
            {
                "Datetime": datetime(2023, 1, 1, 9, 30),
                "Open": 100.0,
                "High": 110.0,
                "Low": 90.0,
                "Close": 105.0,
                "Volume": 1000,
                "Dividends": 0.0,
                "Stock Splits": 0.0,
            }
        ]
    )

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            pass

        def history(self, period="1d", interval="1m", **kwargs) -> pd.DataFrame:
            return dataframe

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_history(stock_ticker, period="1d", interval="1m")
    assert isinstance(result, list)
    assert len(result) == 1
    assert isinstance(result[0], StockHistory)
    assert result[0].open == 100.0
    assert result[0].date.year == 2023


def test_get_dividends_returns_models(stock_repository, stock_ticker, patch_yf):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.dividends = pd.Series([0.5], index=pd.DatetimeIndex(["2023-01-01"]))

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_dividends(stock_ticker)
    assert isinstance(result, list)
    assert isinstance(result[0], StockDividends)


def test_get_splits_returns_models(stock_repository, stock_ticker, patch_yf):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.splits = pd.Series([2], index=pd.DatetimeIndex(["2023-01-01"]))

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_splits(stock_ticker)
    assert isinstance(result, list)
    assert isinstance(result[0], StockSplit)


@pytest.mark.parametrize(
    "attribute,column,field", [("dividends", "Dividends", "dividend"), ("splits", "Stock Splits", "stock_splits")]
)
@pytest.mark.parametrize("as_series", [False, True])
def test_event_history_preserves_values_dates_and_timezone(
    stock_repository, monkeypatch, attribute, column, field, as_series
):
    dates = pd.DatetimeIndex(["2024-01-02", "2024-01-02"], tz="America/New_York", name="date")
    # Current Yahoo event frames may include dividend currency metadata.
    frame = pd.DataFrame({column: [0.25, 2.0], "currency": ["USD", "USD"]}, index=dates)
    payload = frame[column] if as_series else frame
    original = payload.copy(deep=True)
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(**{attribute: payload}))

    events = getattr(stock_repository, f"get_{attribute}")("AAPL")

    assert [getattr(event, field) for event in events] == [0.25, 2.0]
    date_field = "date_" if attribute == "dividends" else "date"
    assert [getattr(event, date_field) for event in events] == list(dates)
    assert all(getattr(event, date_field).utcoffset().total_seconds() == -18000 for event in events)
    if as_series:
        pd.testing.assert_series_equal(payload, original)
    else:
        pd.testing.assert_frame_equal(payload, original)


@pytest.mark.parametrize("attribute", ["dividends", "splits"])
@pytest.mark.parametrize("payload", [None, pd.Series(dtype=float), pd.DataFrame()])
def test_empty_event_history_remains_absent(stock_repository, monkeypatch, attribute, payload):
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(**{attribute: payload}))
    assert getattr(stock_repository, f"get_{attribute}")("AAPL") == []


@pytest.mark.parametrize("attribute,column", [("dividends", "Dividends"), ("splits", "Stock Splits")])
@pytest.mark.parametrize(
    "malformation",
    ["mapping", "missing_column", "bad_date", "numeric_date", "missing_date", "nan", "inf", "bad_number"],
)
def test_malformed_event_history_is_a_provider_contract_error(
    stock_repository, monkeypatch, attribute, column, malformation
):
    payload = pd.DataFrame({column: [2.0]}, index=pd.DatetimeIndex(["2024-01-02"]))
    if malformation == "mapping":
        payload = {"Date": "2024-01-02", column: 2.0}
    elif malformation == "missing_column":
        payload = payload.rename(columns={column: "unexpected"})
    elif malformation in {"bad_date", "numeric_date", "missing_date"}:
        payload.index = [{"bad_date": "invalid", "numeric_date": 0, "missing_date": pd.NaT}[malformation]]
    else:
        payload[column] = [{"nan": float("nan"), "inf": float("inf"), "bad_number": "invalid"}[malformation]]
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(**{attribute: payload}))
    with pytest.raises(ProviderContractError):
        getattr(stock_repository, f"get_{attribute}")("AAPL")


def test_get_news_returns_models(stock_repository, stock_ticker, patch_yf):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.news = [{"id": "news1", "content": {"title": "News Title", "link": "http://example.com"}}]

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_news(stock_ticker)
    assert isinstance(result, list)
    assert isinstance(result[0], NewsItem)


def test_get_corporate_actions_returns_models(stock_repository, stock_ticker, patch_yf):
    class FakeActions:
        def reset_index(self):
            return self

        def to_dict(self, orient="records"):
            return [{"Date": "2023-01-01", "Dividends": 0.5, "Stock Splits": 2.0}]

        def iterrows(self):
            yield 0, SimpleNamespace(to_dict=lambda: {"Date": "2023-01-01", "Dividends": 0.5, "Stock Splits": 2.0})

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.actions = FakeActions()

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_corporate_actions(stock_ticker)
    assert isinstance(result, list)
    assert isinstance(result[0], CorporateActions)


@pytest.mark.parametrize(
    ("method_name", "info_payload", "expected_field", "expected_value"),
    [
        ("get_financial_summary", {"totalRevenue": 100, "revenueGrowth": 0.1}, "total_revenue", 100),
        ("get_risk_metrics", {"auditRisk": 1, "boardRisk": 2}, "audit_risk", 1),
        ("get_dividend_summary", {"dividendRate": 1.5, "dividendYield": 0.02}, "dividend_rate", 1.5),
        ("get_price_target", {"targetHighPrice": 200.0, "targetLowPrice": 150.0}, "target_high_price", 200.0),
        (
            "get_extended_financial_summary",
            {"marketCap": 1_000_000_000, "enterpriseValue": 900_000_000},
            "market_cap",
            1_000_000_000,
        ),
        ("get_quick_technical_indicators", {"currentPrice": 150.0, "fiftyDayAverage": 148.0}, "current_price", 150.0),
    ],
)
def test_info_based_methods_return_typed_models(
    stock_repository, stock_ticker, patch_yf, method_name, info_payload, expected_field, expected_value
):
    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            self.info = info_payload

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    method = getattr(stock_repository, method_name)
    result = method(stock_ticker)

    # A typed model, not a bare dict, so the tool exposes an output schema.
    assert isinstance(result, BaseModel)
    assert getattr(result, expected_field) == expected_value


def test_get_history_invalid_period_raises(stock_repository, stock_ticker):
    with pytest.raises(ValueError, match="Invalid period"):
        stock_repository.get_history(stock_ticker, period="invalid")


def test_get_history_invalid_interval_raises(stock_repository, stock_ticker):
    with pytest.raises(ValueError, match="Invalid interval"):
        stock_repository.get_history(stock_ticker, interval="invalid")


def test_get_valuation_history_transposes_periods_to_records(stock_repository, stock_ticker, patch_yf):
    """yfinance returns metrics as rows and periods as columns; the
    repository must transpose that into one record per period."""
    df = pd.DataFrame(
        {
            "Current": [100.0, 20.5],
            "6/30/2026": [90.0, 18.0],
        },
        index=["Market Cap", "Trailing P/E"],
    )

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            pass

        def get_valuation_measures(self, freq="quarterly", periods=5):
            return df

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_valuation_history(stock_ticker)

    assert len(result) == 2
    assert all(isinstance(entry, ValuationMeasuresEntry) for entry in result)
    assert result[0].period == "Current"
    assert result[0].market_cap == 100.0
    assert result[0].trailing_pe == 20.5
    assert result[1].period == "6/30/2026"
    assert result[1].market_cap == 90.0


def test_get_valuation_history_empty_for_unsupported_instrument(stock_repository, stock_ticker, patch_yf):
    """Valuation measures do not apply to some instruments (e.g.
    cryptocurrencies); yfinance returns an empty DataFrame, and this must
    become an empty list rather than a construction error."""

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            pass

        def get_valuation_measures(self, freq="quarterly", periods=5):
            return pd.DataFrame()

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_valuation_history(stock_ticker)

    assert result == []


def test_get_valuation_history_normalizes_nan_metrics_to_none(stock_repository, stock_ticker, patch_yf):
    """A company without 5-year growth estimates legitimately has no PEG
    ratio; yfinance represents that gap as float NaN, which must become
    None rather than the invalid JSON literal NaN."""
    df = pd.DataFrame(
        {"Current": [float("nan")]},
        index=["PEG Ratio (5yr expected)"],
    )

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            pass

        def get_valuation_measures(self, freq="quarterly", periods=5):
            return df

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    result = stock_repository.get_valuation_history(stock_ticker)

    assert result[0].peg_ratio is None


def test_get_valuation_history_forwards_freq_and_periods(stock_repository, stock_ticker, patch_yf):
    """freq and periods must actually reach yfinance, not be silently
    dropped."""
    captured = {}

    class FakeTicker:
        def __init__(self, ticker: str, session=None):
            pass

        def get_valuation_measures(self, freq="quarterly", periods=5):
            captured["freq"] = freq
            captured["periods"] = periods
            return pd.DataFrame()

    patch_yf("openmarkets.providers.yahoo.repositories.stock", SimpleNamespace(Ticker=FakeTicker))

    stock_repository.get_valuation_history(stock_ticker, freq="yearly", periods=2)

    assert captured == {"freq": "yearly", "periods": 2}
