"""Unit tests for YFinanceFundsRepository."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.providers.yahoo.repositories.funds import YFinanceFundsRepository


@pytest.mark.parametrize(
    "method,attribute",
    [
        ("get_fund_info", "info"),
        ("get_fund_sector_weighting", "sector_weightings"),
        ("get_fund_overview", "fund_overview"),
        ("get_fund_asset_class_holdings", "asset_classes"),
        ("get_fund_operations", "fund_operations"),
    ],
)
def test_unknown_fund_payloads_do_not_fabricate_successful_empty_models(monkeypatch, method, attribute):
    payload = {"provider_changed_field": 123}
    funds = SimpleNamespace(**{attribute: payload})
    ticker = SimpleNamespace(info=payload, get_funds_data=lambda: funds)
    monkeypatch.setattr("openmarkets.providers.yahoo.repositories.funds.yf.Ticker", lambda *a, **kw: ticker)
    with pytest.raises(ProviderContractError):
        getattr(YFinanceFundsRepository(), method)("SPY")


@pytest.mark.parametrize(
    "payload",
    [
        {"index": "SPY"},
        {"SPY": {"unrecognized metric": 1}},
        pd.DataFrame({"SPY": [1]}, index=["unrecognized metric"]),
    ],
)
def test_a_fund_identifier_alone_is_not_an_operations_summary(monkeypatch, payload):
    ticker = SimpleNamespace(get_funds_data=lambda: SimpleNamespace(fund_operations=payload))
    monkeypatch.setattr("openmarkets.providers.yahoo.repositories.funds.yf.Ticker", lambda *a, **kw: ticker)
    with pytest.raises(ProviderContractError, match="no recognized operation metrics"):
        YFinanceFundsRepository().get_fund_operations("SPY")


@pytest.mark.parametrize("value", [None, 0])
def test_fund_operations_preserve_reported_nulls_and_zeros(monkeypatch, value):
    ticker = SimpleNamespace(
        get_funds_data=lambda: SimpleNamespace(fund_operations={"index": "SPY", "Annual Report Expense Ratio": value})
    )
    monkeypatch.setattr("openmarkets.providers.yahoo.repositories.funds.yf.Ticker", lambda *a, **kw: ticker)
    result = YFinanceFundsRepository().get_fund_operations("SPY")
    assert result is not None
    assert result.index == "SPY"
    assert result.annual_report_expense_ratio == value


class TestYFinanceFundsRepository:
    """Test suite for YFinanceFundsRepository."""

    def setup_method(self):
        """Set up test fixtures."""
        self.repo = YFinanceFundsRepository()
        self.ticker = "SPY"

    @patch("yfinance.Ticker")
    def test_get_fund_info(self, mock_ticker):
        """Test fund info retrieval."""
        info_data = {
            "symbol": "SPY",
            "yield": 1.5,
            "category": "Large Blend",
        }
        mock_ticker.return_value.info = info_data

        result = self.repo.get_fund_info(self.ticker)
        assert result is not None

    @patch("yfinance.Ticker")
    def test_get_fund_sector_weighting(self, mock_ticker):
        """Test fund sector weighting retrieval."""
        mock_fund_data = MagicMock()
        mock_fund_data.sector_weightings = {"technology": 0.3, "healthcare": 0.2}
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_sector_weighting(self.ticker)

        assert result is not None

    @patch("yfinance.Ticker")
    def test_get_fund_sector_weighting_none(self, mock_ticker):
        """Test fund sector weighting when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_sector_weighting(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_sector_weighting_no_attr(self, mock_ticker):
        """Test fund sector weighting when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_sector_weighting(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_operations(self, mock_ticker):
        """Test fund operations retrieval."""
        ops_data = {"Annual Report Expense Ratio": 0.09}
        mock_fund_data = MagicMock()
        mock_fund_data.fund_operations = ops_data
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_operations(self.ticker)

        assert result is not None
        assert result.annual_report_expense_ratio == 0.09

    @patch("yfinance.Ticker")
    def test_get_fund_operations_normalizes_current_provider_dataframe(self, mock_ticker):
        operations = pd.DataFrame(
            {
                "SPY": [0.000945, 0.03, 496384.34],
                "Category Average": [0.0072, 0.94, 100000.0],
            },
            index=["Annual Report Expense Ratio", "Annual Holdings Turnover", "Total Net Assets"],
        )
        mock_ticker.return_value.get_funds_data.return_value = MagicMock(fund_operations=operations)
        result = self.repo.get_fund_operations("SPY")
        assert result is not None
        assert result.index == "SPY"
        assert result.annual_report_expense_ratio == 0.000945
        assert result.total_net_assets == 496384.34

    @patch("yfinance.Ticker")
    def test_get_fund_operations_none(self, mock_ticker):
        """Test fund operations when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_operations(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_operations_no_attr(self, mock_ticker):
        """Test fund operations when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_operations(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_overview(self, mock_ticker):
        """Test fund overview retrieval."""
        overview_data = {"categoryName": "Large Blend", "family": "Example Fund Family"}
        mock_fund_data = MagicMock()
        mock_fund_data.fund_overview = overview_data
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_overview(self.ticker)

        assert result is not None
        assert result.category_name == "Large Blend"

    @patch("yfinance.Ticker")
    def test_get_fund_overview_none(self, mock_ticker):
        """Test fund overview when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_overview(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_overview_no_attr(self, mock_ticker):
        """Test fund overview when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_overview(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_top_holdings(self, mock_ticker):
        """Test fund top holdings retrieval."""
        df = pd.DataFrame(
            {"Symbol": ["AAPL", "MSFT"], "Name": ["Apple Inc", "Microsoft Corp"], "Holding Percent": [0.05, 0.04]}
        )
        mock_fund_data = MagicMock()
        mock_fund_data.top_holdings = df
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_top_holdings(self.ticker)

        assert isinstance(result, list)
        assert len(result) > 0

    @patch("yfinance.Ticker")
    def test_get_fund_top_holdings_none(self, mock_ticker):
        """Test fund top holdings when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_top_holdings(self.ticker)

        assert result == []

    @patch("yfinance.Ticker")
    def test_get_fund_top_holdings_no_attr(self, mock_ticker):
        """Test fund top holdings when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_top_holdings(self.ticker)

        assert result == []

    @patch("yfinance.Ticker")
    def test_get_fund_bond_holdings(self, mock_ticker):
        """Test fund bond holdings retrieval."""
        df = pd.DataFrame([[5.0], [10.0]], index=["Duration", "Maturity"], columns=["Bonds"])
        mock_fund_data = MagicMock()
        mock_fund_data.bond_holdings = df
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_bond_holdings(self.ticker)

        assert isinstance(result, list)
        assert len(result) > 0
        assert result[0].duration == 5.0
        assert result[0].maturity == 10.0

    @patch("yfinance.Ticker")
    def test_get_fund_bond_holdings_none(self, mock_ticker):
        """Test fund bond holdings when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_bond_holdings(self.ticker)

        assert result == []

    @patch("yfinance.Ticker")
    def test_get_fund_bond_holdings_no_attr(self, mock_ticker):
        """Test fund bond holdings when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_bond_holdings(self.ticker)

        assert result == []

    @patch("yfinance.Ticker")
    def test_get_fund_equity_holdings(self, mock_ticker):
        """Test fund equity holdings retrieval."""
        df = pd.DataFrame([[15.0], [2.5]], index=["Price/Earnings", "Price/Book"], columns=["Equity"])
        mock_fund_data = MagicMock()
        mock_fund_data.equity_holdings = df
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_equity_holdings(self.ticker)

        assert isinstance(result, list)
        assert len(result) > 0
        assert result[0].price_to_earnings == 15.0
        assert result[0].price_to_book == 2.5

    @patch("yfinance.Ticker")
    def test_get_fund_equity_holdings_none(self, mock_ticker):
        """Test fund equity holdings when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_equity_holdings(self.ticker)

        assert result == []

    @patch("yfinance.Ticker")
    def test_get_fund_equity_holdings_no_attr(self, mock_ticker):
        """Test fund equity holdings when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_equity_holdings(self.ticker)

        assert result == []

    @patch("yfinance.Ticker")
    def test_get_fund_asset_class_holdings(self, mock_ticker):
        """Test fund asset class holdings retrieval."""
        asset_classes = {"stockPosition": 0.7, "bondPosition": 0.3}
        mock_fund_data = MagicMock()
        mock_fund_data.asset_classes = asset_classes
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_asset_class_holdings(self.ticker)

        assert result is not None
        assert result.stock_position == 0.7
        assert result.bond_position == 0.3

    @patch("yfinance.Ticker")
    def test_get_fund_asset_class_holdings_none(self, mock_ticker):
        """Test fund asset class holdings when data is None."""
        mock_ticker.return_value.get_funds_data.return_value = None

        result = self.repo.get_fund_asset_class_holdings(self.ticker)

        assert result is None

    @patch("yfinance.Ticker")
    def test_get_fund_asset_class_holdings_no_attr(self, mock_ticker):
        """Test fund asset class holdings when attribute doesn't exist."""
        mock_fund_data = MagicMock(spec=[])
        mock_ticker.return_value.get_funds_data.return_value = mock_fund_data

        result = self.repo.get_fund_asset_class_holdings(self.ticker)

        assert result is None
