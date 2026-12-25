"""Real WSJ Michelangelo API tests for FixedIncomeService."""

import pytest

from openmarkets.providers.wsj.services.fixed_income import FixedIncomeService
from openmarkets.schemas.fixed_income import FixedIncomeHistory, TreasuryYieldCurve
from tests.live.conftest import tolerate_network_errors


def test_get_treasury_yield_curve_live():
    with tolerate_network_errors("WSJ Treasury Yield Curve"):
        svc = FixedIncomeService()
        curve = svc.get_treasury_yield_curve()

        assert isinstance(curve, TreasuryYieldCurve)
        assert len(curve.yields) >= 6
        assert all(pt.yield_percent > 0 for pt in curve.yields)
        assert curve.spread_2y_10y_bps is not None


def test_get_treasury_yield_history_live():
    with tolerate_network_errors("WSJ 10Y Yield History"):
        svc = FixedIncomeService()
        history = svc.get_treasury_yield_history("10Y", timeframe="P1M")

        assert isinstance(history, FixedIncomeHistory)
        assert history.maturity == "10Y"
        assert len(history.data_points) > 0
        assert all(pt.yield_percent > 0 for pt in history.data_points)


def test_get_global_sovereign_yields_live():
    result = FixedIncomeService().get_global_sovereign_yields()
    quotes = {quote.symbol: quote for quote in result.sovereigns}
    expected = {"US10Y", "DE10Y", "UK10Y", "JP10Y", "CA10Y", "FR10Y", "IT10Y", "AU10Y", "ES10Y"}
    assert set(quotes) | set(result.missing_symbols) == expected
    assert "US10Y" in quotes and len(quotes) >= 6
    us = quotes["US10Y"]
    assert us.spread_vs_us10y_bps == 0
    for quote in quotes.values():
        if quote.date == us.date:
            assert quote.spread_vs_us10y_bps == pytest.approx((quote.yield_percent - us.yield_percent) * 100, abs=0.01)
        else:
            assert quote.spread_vs_us10y_bps is None
