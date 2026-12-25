"""Unit tests for market repositories."""

from unittest.mock import patch

import pytest

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.providers.wsj.repositories.markets import WSJMarketsRepository
from openmarkets.providers.yahoo.repositories.markets import YFinanceMarketsRepository
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot


def test_market_status_rejects_unsupported_region_before_fetching():
    with patch("yfinance.Market") as market:
        with pytest.raises(ValueError, match="RATES"):
            YFinanceMarketsRepository().get_market_status("RATES")
        market.assert_not_called()


def test_missing_us_market_status_is_data_unavailable():
    with patch("yfinance.Market") as market:
        market.return_value.status = None
        with pytest.raises(DataUnavailableError, match="US"):
            YFinanceMarketsRepository().get_market_status("US")


def test_wsj_get_global_indices():
    repo = WSJMarketsRepository()
    mock_raw = {
        "TimeInfo": {"Ticks": [1616457600000]},
        "Series": [{"DataPoints": [[5000.25]]}],
    }

    with patch("openmarkets.providers.wsj.repositories.markets.fetch_wsj_timeseries", return_value=mock_raw):
        snapshot = repo.get_global_indices()
        assert isinstance(snapshot, GlobalMarketSnapshot)
        assert len(snapshot.indices) > 0
        assert all(isinstance(q, GlobalIndexQuote) for q in snapshot.indices)
        spx = next((q for q in snapshot.indices if q.symbol == "SP500"), None)
        assert spx is not None
        assert spx.value == 5000.25


def test_wsj_get_volatility_vix():
    repo = WSJMarketsRepository()
    mock_raw = {
        "TimeInfo": {"Ticks": [1616457600000]},
        "Series": [{"DataPoints": [[15.42]]}],
    }

    with patch("openmarkets.providers.wsj.repositories.markets.fetch_wsj_timeseries", return_value=mock_raw):
        vix = repo.get_volatility_vix()
        assert isinstance(vix, GlobalIndexQuote)
        assert vix.symbol == "VIX"
        assert vix.value == 15.42
