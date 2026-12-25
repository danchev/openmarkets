"""Real Yahoo Finance API tests for FundsService.

This service had zero coverage at the service layer before this file.
"""

import pytest

from openmarkets.providers.yahoo.services.funds import FundsService
from tests.live.conftest import STABLE_FUND, tolerate_network_errors


def test_get_fund_info_against_real_api():
    with tolerate_network_errors("get_fund_info"):
        result = FundsService().get_fund_info(STABLE_FUND)

    assert result is not None
    assert result.currency == "USD"
    assert result.total_assets is not None and result.total_assets > 0


def test_get_fund_sector_weighting_against_real_api():
    with tolerate_network_errors("get_fund_sector_weighting"):
        result = FundsService().get_fund_sector_weighting(STABLE_FUND)
    assert result is not None
    weights = [value for value in result.model_dump().values() if value is not None]
    assert weights and all(0 <= weight <= 1 for weight in weights)
    assert sum(weights) == pytest.approx(1, abs=0.02)


def test_get_fund_operations_against_real_api():
    with tolerate_network_errors("get_fund_operations"):
        result = FundsService().get_fund_operations(STABLE_FUND)

    assert result is not None
    assert result.annual_report_expense_ratio is not None
    assert result.annual_holdings_turnover is not None


def test_get_fund_overview_against_real_api():
    with tolerate_network_errors("get_fund_overview"):
        result = FundsService().get_fund_overview(STABLE_FUND)
    assert result is not None
    assert result.category_name and result.family and result.legal_type


def test_get_fund_top_holdings_against_real_api():
    with tolerate_network_errors("get_fund_top_holdings"):
        result = FundsService().get_fund_top_holdings(STABLE_FUND)

    assert isinstance(result, list)
    assert result
    assert all(row.symbol and row.name and 0 < row.holding_percent <= 1 for row in result)


def test_get_fund_bond_holdings_against_real_api():
    with tolerate_network_errors("get_fund_bond_holdings"):
        result = FundsService().get_fund_bond_holdings("AGG")

    assert isinstance(result, list)
    fund = next(row for row in result if row.fund == "AGG")
    assert fund.duration is not None and fund.duration > 0
    assert fund.maturity is not None and fund.maturity > 0


def test_get_fund_equity_holdings_against_real_api():
    with tolerate_network_errors("get_fund_equity_holdings"):
        result = FundsService().get_fund_equity_holdings(STABLE_FUND)

    assert isinstance(result, list)
    fund = next(row for row in result if row.fund == STABLE_FUND)
    assert fund.price_to_earnings is not None and fund.price_to_earnings > 0


def test_get_fund_asset_class_holdings_against_real_api():
    with tolerate_network_errors("get_fund_asset_class_holdings"):
        result = FundsService().get_fund_asset_class_holdings(STABLE_FUND)
    assert result is not None
    assert result.stock_position is not None and 0 < result.stock_position <= 1
    assert sum(value for value in result.model_dump().values() if value is not None) == pytest.approx(1, abs=0.02)
