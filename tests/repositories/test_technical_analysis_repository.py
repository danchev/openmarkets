"""Unit tests for YFinanceTechnicalAnalysisRepository."""

import math
from statistics import stdev
from unittest.mock import patch

import pytest

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.repositories.technical_analysis import (
    YFinanceTechnicalAnalysisRepository,
)
from tests.price_fixtures import dated_history


class TestYFinanceTechnicalAnalysisRepository:
    """Test suite for YFinanceTechnicalAnalysisRepository."""

    def setup_method(self):
        """Set up test fixtures."""
        self.repo = YFinanceTechnicalAnalysisRepository()
        self.ticker = "AAPL"

    @patch("yfinance.Ticker")
    def test_get_technical_indicators_success(self, mock_ticker):
        """Test successful retrieval of technical indicators."""
        df = dated_history(
            {
                "Close": [100.0, 101.0, 102.0, 103.0, 104.0] * 50,
                "High": [105.0, 106.0, 107.0, 108.0, 109.0] * 50,
                "Low": [95.0, 96.0, 97.0, 98.0, 99.0] * 50,
                "Volume": [1000000] * 250,
            }
        )
        mock_ticker.return_value.history.return_value = df

        result = self.repo.get_technical_indicators(self.ticker)

        assert isinstance(result, dict)
        assert "current_price" in result
        assert "fifty_two_week_high" in result
        assert "fifty_two_week_low" in result
        assert "average_volume" in result
        assert "sma_20" in result
        assert "sma_50" in result
        assert "sma_200" in result
        assert result["current_price"] == 104.0

    @patch("yfinance.Ticker")
    def test_get_technical_indicators_empty_history(self, mock_ticker):
        """Test missing-data classification when history is empty."""
        mock_ticker.return_value.history.return_value = dated_history()

        with pytest.raises(DataUnavailableError, match="No price history"):
            self.repo.get_technical_indicators(self.ticker)

    @patch("yfinance.Ticker")
    def test_get_technical_indicators_with_insufficient_data_for_sma(self, mock_ticker):
        """Test technical indicators with insufficient data for all SMAs."""
        df = dated_history(
            {
                "Close": [100.0, 101.0, 102.0, 103.0, 104.0],
                "High": [105.0, 106.0, 107.0, 108.0, 109.0],
                "Low": [95.0, 96.0, 97.0, 98.0, 99.0],
                "Volume": [1000000] * 5,
            }
        )
        mock_ticker.return_value.history.return_value = df

        result = self.repo.get_technical_indicators(self.ticker)

        assert result["sma_20"] is None
        assert result["sma_50"] is None
        assert result["sma_200"] is None

    @patch("yfinance.Ticker")
    def test_get_technical_indicators_with_zero_price_range(self, mock_ticker):
        """Test when 52-week high equals low (zero range)."""
        df = dated_history(
            {
                "Close": [100.0] * 250,
                "High": [100.0] * 250,
                "Low": [100.0] * 250,
                "Volume": [1000000] * 250,
            }
        )
        mock_ticker.return_value.history.return_value = df

        result = self.repo.get_technical_indicators(self.ticker)

        assert result["price_position_in_52w_range_percent"] is None

    @patch("yfinance.Ticker")
    def test_get_volatility_metrics_success(self, mock_ticker):
        """Test successful retrieval of volatility metrics."""
        df = dated_history({"Close": [100.0, 102.0, 101.0, 105.0, 103.0] * 50})
        mock_ticker.return_value.history.return_value = df

        result = self.repo.get_volatility_metrics(self.ticker)

        assert isinstance(result, dict)
        assert "daily_volatility" in result
        assert "annualized_volatility" in result
        assert "max_daily_gain_percent" in result
        assert "max_daily_loss_percent" in result
        assert "positive_days" in result
        assert "negative_days" in result
        assert "total_trading_days" in result
        assert "positive_days_percentage" in result

    @patch("yfinance.Ticker")
    def test_get_volatility_metrics_empty_history(self, mock_ticker):
        """Test missing-data classification when history is empty."""
        mock_ticker.return_value.history.return_value = dated_history()

        with pytest.raises(DataUnavailableError, match="No price history"):
            self.repo.get_volatility_metrics(self.ticker)

    @patch("yfinance.Ticker")
    def test_volatility_excludes_returns_adjacent_to_missing_closes(self, mock_ticker):
        mock_ticker.return_value.history.return_value = dated_history(
            {"Close": [100.0, 110.0, None, 220.0, 198.0, 217.8]}
        )

        result = self.repo.get_volatility_metrics(self.ticker)

        # The gap supplies neither a fabricated zero return nor a +100% return
        # spanning two observations. Only +10%, -10%, +10% are observed.
        expected_volatility = stdev([0.1, -0.1, 0.1])
        assert result["daily_volatility"] == pytest.approx(expected_volatility)
        assert result["annualized_volatility"] == pytest.approx(expected_volatility * math.sqrt(252))
        assert result["total_trading_days"] == 3
        assert result["positive_days"] == 2
        assert result["negative_days"] == 1
        assert result["max_daily_gain_percent"] == pytest.approx(10.0)
        assert result["max_daily_loss_percent"] == pytest.approx(-10.0)

    @patch("yfinance.Ticker")
    def test_volatility_requires_two_observed_returns_after_excluding_gaps(self, mock_ticker):
        mock_ticker.return_value.history.return_value = dated_history({"Close": [100.0, None, 110.0, 121.0]})

        # Three observed prices do not supply two adjacent return observations.
        with pytest.raises(DataUnavailableError, match="required for volatility metrics"):
            self.repo.get_volatility_metrics(self.ticker)

    @patch("yfinance.Ticker")
    @pytest.mark.parametrize("closes", [[100.0], [100.0, 100.0]])
    def test_get_volatility_metrics_rejects_insufficient_samples(self, mock_ticker, closes):
        mock_ticker.return_value.history.return_value = dated_history({"Close": closes})
        with pytest.raises(DataUnavailableError, match="three valid closing prices"):
            self.repo.get_volatility_metrics(self.ticker)

    @patch("yfinance.Ticker")
    def test_get_support_resistance_levels_success(self, mock_ticker):
        """Test successful retrieval of support and resistance levels."""
        df = dated_history(
            {
                "Close": [100.0] * 100,
                "High": list(range(90, 190)),
                "Low": list(range(50, 150)),
            }
        )
        mock_ticker.return_value.history.return_value = df

        result = self.repo.get_support_resistance_levels(self.ticker)

        assert isinstance(result, dict)
        assert "current_price" in result
        assert "resistance_levels" in result
        assert "support_levels" in result
        assert "nearest_resistance" in result
        assert "nearest_support" in result
        assert result["current_price"] == 100.0

    @patch("yfinance.Ticker")
    def test_get_support_resistance_levels_empty_history(self, mock_ticker):
        """Test missing-data classification when history is empty."""
        mock_ticker.return_value.history.return_value = dated_history()

        with pytest.raises(DataUnavailableError, match="No price history"):
            self.repo.get_support_resistance_levels(self.ticker)
