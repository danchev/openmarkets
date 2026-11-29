import pandas as pd
import pytest

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.repositories.technical_analysis import YFinanceTechnicalAnalysisRepository


@pytest.fixture
def technical_analysis_repository() -> YFinanceTechnicalAnalysisRepository:
    return YFinanceTechnicalAnalysisRepository()


def test_get_technical_indicators_with_hist(monkeypatch, technical_analysis_repository, hist_factory):
    df = hist_factory(
        [1, 2, 3, 4, 5] * 50,
        high_values=[2, 3, 4, 5, 6] * 50,
        low_values=[1, 1, 2, 2, 3] * 50,
        volume_values=[100, 200, 150, 130, 110] * 50,
    )

    class FakeTicker:
        def __init__(self, ticker, session=None):
            pass

        def history(self, period="6mo", **kwargs):
            return df

    monkeypatch.setattr("yfinance.Ticker", FakeTicker)

    out = technical_analysis_repository.get_technical_indicators("A")
    assert "current_price" in out
    assert "sma_20" in out


def test_get_technical_indicators_empty_raises(monkeypatch, technical_analysis_repository):
    class FakeTickerEmpty:
        def __init__(self, ticker, session=None):
            pass

        def history(self, period="6mo", **kwargs):
            return pd.DataFrame()

    monkeypatch.setattr("yfinance.Ticker", FakeTickerEmpty)

    with pytest.raises(DataUnavailableError):
        technical_analysis_repository.get_technical_indicators("A")


def test_get_volatility_metrics(monkeypatch, technical_analysis_repository, hist_factory):
    # construct close series with variability
    close = [100, 102, 101, 103, 105, 107, 110]
    df = hist_factory(close)

    class FakeTicker:
        def __init__(self, ticker, session=None):
            pass

        def history(self, period="1y", **kwargs):
            return df

    monkeypatch.setattr("yfinance.Ticker", FakeTicker)

    out = technical_analysis_repository.get_volatility_metrics("A")
    assert "daily_volatility" in out
    assert "positive_days" in out
    assert "total_trading_days" in out
