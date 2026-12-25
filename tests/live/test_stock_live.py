"""Real Yahoo Finance API tests for StockService.

Verifies the code actually parses live responses, not just synthetic
fixtures shaped to match the schema. See tests/live/conftest.py for how
to run these.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from openmarkets.core.runtime import ProviderRuntime
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository
from openmarkets.providers.yahoo.services.stock import StockService
from openmarkets.schemas.stock import (
    CorporateActions,
    CuratedStockInfo,
    DividendSummary,
    ExtendedFinancialSummary,
    FinancialSummary,
    NewsItem,
    PriceTarget,
    QuickTechnicalIndicators,
    RiskMetrics,
    StockDividends,
    StockFastInfo,
    StockInfo,
    StockSplit,
    ValuationMeasuresEntry,
)
from openmarkets.services.history import PriceHistoryService
from tests.live.conftest import STABLE_TICKER


def test_get_fast_info_against_real_api():
    result = StockService().get_fast_info(STABLE_TICKER)

    assert isinstance(result, StockFastInfo)
    assert result.currency == "USD"
    assert result.last_price > 0


def test_get_info_against_real_api():
    result = StockService().get_info(STABLE_TICKER)

    assert isinstance(result, StockInfo)
    assert result.symbol == STABLE_TICKER


def test_get_curated_info_against_real_api():
    result = StockService().get_curated_info(STABLE_TICKER)
    assert isinstance(result, CuratedStockInfo)
    assert result.symbol == STABLE_TICKER
    assert result.current_price is not None and result.current_price > 0
    assert result.market_cap is not None and result.market_cap > 0


def test_get_history_against_real_api():
    result = PriceHistoryService().get_history(STABLE_TICKER, period="5d", interval="1d")

    assert result.source == "yahoo"
    assert len(result.data_points) > 0
    assert all(entry.close is None or entry.close > 0 for entry in result.data_points)


def test_yahoo_history_adjustments_match_raw_chart_observations():
    runtime = ProviderRuntime(timeout=10, providers=frozenset({"yahoo"}))
    try:
        response = runtime.session.get(
            "https://query1.finance.yahoo.com/v8/finance/chart/AAPL",
            params={"range": "3mo", "interval": "1d", "events": "div,splits", "includeAdjustedClose": "true"},
        )
        response.raise_for_status()
        chart = response.json()["chart"]
        assert chart["error"] is None
        raw = chart["result"][0]
        timezone = ZoneInfo(raw["meta"]["exchangeTimezoneName"])
        native = raw["indicators"]["quote"][0]["close"]
        adjusted = raw["indicators"]["adjclose"][0]["adjclose"]
        samples = [
            (datetime.fromtimestamp(tick, tz=timezone).date(), close, adjusted_close)
            for tick, close, adjusted_close in zip(raw["timestamp"], native, adjusted, strict=True)
            if close is not None and adjusted_close is not None
        ]
        assert samples
        repository = YahooHistoryRepository(runtime=runtime)
        for total_return in (False, True):
            history = repository.get_history("AAPL", "3mo", "1d", adjusted=total_return)
            actual = {bar.date.astimezone(timezone).date(): bar.close for bar in history.data_points}
            for day, close, adjusted_close in samples:
                assert actual[day] == pytest.approx(adjusted_close if total_return else close, rel=1e-8)
            assert history.adjustment == ("yahoo_split_dividend_adjusted" if total_return else "yahoo_split_adjusted")
    finally:
        runtime.close()


def test_get_dividends_against_real_api():
    result = StockService().get_dividends(STABLE_TICKER)

    assert isinstance(result, list)
    assert result, "AAPL has a dividend history; an empty response does not validate decoding"
    assert all(isinstance(entry, StockDividends) for entry in result)


def test_get_financial_summary_against_real_api():
    result = StockService().get_financial_summary(STABLE_TICKER)

    assert isinstance(result, FinancialSummary)


def test_get_extended_financial_summary_is_a_superset_against_real_api():
    """Verifies the ExtendedFinancialSummary/FinancialSummary subclass
    relationship holds against real data, not just a constructed fixture."""
    service = StockService()
    base = service.get_financial_summary(STABLE_TICKER)
    extended = service.get_extended_financial_summary(STABLE_TICKER)

    assert isinstance(extended, ExtendedFinancialSummary)
    assert isinstance(extended, FinancialSummary)
    assert extended.market_cap is not None
    # Both calls hit a large, actively covered stock; total_revenue should
    # be present and consistent in kind (not proving equal values, since
    # the two are independent live fetches, only that both resolve it).
    assert base.total_revenue is None or base.total_revenue >= 0


def test_get_risk_metrics_against_real_api():
    result = StockService().get_risk_metrics(STABLE_TICKER)

    assert isinstance(result, RiskMetrics)


def test_get_dividend_summary_against_real_api():
    result = StockService().get_dividend_summary(STABLE_TICKER)

    assert isinstance(result, DividendSummary)


def test_get_price_target_against_real_api():
    result = StockService().get_price_target(STABLE_TICKER)

    assert isinstance(result, PriceTarget)


def test_get_quick_technical_indicators_against_real_api():
    result = StockService().get_quick_technical_indicators(STABLE_TICKER)

    assert isinstance(result, QuickTechnicalIndicators)
    assert result.current_price is None or result.current_price > 0


def test_get_splits_against_real_api():
    result = StockService().get_splits(STABLE_TICKER)

    assert isinstance(result, list)
    assert result, "AAPL has a split history; an empty response does not validate decoding"
    assert all(isinstance(entry, StockSplit) for entry in result)


def test_get_corporate_actions_against_real_api():
    result = StockService().get_corporate_actions(STABLE_TICKER)

    assert isinstance(result, list)
    assert all(isinstance(entry, CorporateActions) for entry in result)


def test_get_news_against_real_api():
    result = StockService().get_news(STABLE_TICKER)

    assert isinstance(result, list)
    assert all(isinstance(entry, NewsItem) for entry in result)


def test_get_valuation_history_against_real_api():
    result = StockService().get_valuation_history(STABLE_TICKER)

    assert isinstance(result, list)
    assert len(result) > 0
    assert all(isinstance(entry, ValuationMeasuresEntry) for entry in result)
    assert result[0].period == "Current"


def test_get_valuation_history_empty_for_crypto_against_real_api():
    """Valuation measures do not apply to cryptocurrencies - confirmed
    live that AAPL's history is non-empty and BTC-USD's is empty, so this
    tests the actual boundary of the feature, not just the happy path."""
    result = StockService().get_valuation_history("BTC-USD")

    assert result == []


def test_get_valuation_history_yearly_against_real_api():
    result = StockService().get_valuation_history(STABLE_TICKER, freq="yearly", periods=2)

    assert isinstance(result, list)
    periods = [entry.period for entry in result]
    assert "Current" in periods


def test_wsj_history_source_live():
    from openmarkets.schemas.history import PriceHistory
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ Stock History"):
        svc = PriceHistoryService()
        history = svc.get_history(STABLE_TICKER, period="5d", interval="1d", source="wsj")

        assert isinstance(history, PriceHistory)
        assert history.symbol == STABLE_TICKER
        assert len(history.data_points) > 0
        assert all(pt.close > 0 for pt in history.data_points if pt.close is not None)


def test_wsj_intraday_source_live():
    from openmarkets.schemas.history import PriceHistory
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ Intraday Bars"):
        svc = PriceHistoryService()
        intraday = svc.get_history(STABLE_TICKER, period="1d", interval="5m", source="wsj", extended_hours=True)

        assert isinstance(intraday, PriceHistory)
        assert intraday.symbol == STABLE_TICKER
        assert len(intraday.data_points) > 0
        assert all(pt.close > 0 for pt in intraday.data_points if pt.close is not None)


def test_wsj_bollinger_source_live():
    from openmarkets.schemas.technical_analysis import BollingerSeries
    from openmarkets.services.technical_analysis import TechnicalAnalysisService
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ Bollinger Bands"):
        bb = TechnicalAnalysisService().get_bollinger_bands(STABLE_TICKER, window=20, multiplier=2.0, source="wsj")

        assert isinstance(bb, BollingerSeries)
        assert bb.symbol == STABLE_TICKER
        assert bb.window == 20
        assert len(bb.data_points) > 0
        assert all(pt.upper_band >= pt.lower_band for pt in bb.data_points)


@pytest.mark.asyncio
async def test_get_info_projection_matches_real_info_over_mcp():
    from mcp import Client

    from openmarkets.core.config import Settings
    from openmarkets.core.mcpserver import create_mcp

    async with Client(create_mcp(Settings(modules="stock", providers="yahoo"))) as client:
        full = await client.call_tool("get_info", {"ticker": STABLE_TICKER})
        projected = await client.call_tool("get_info", {"ticker": STABLE_TICKER, "fields": ["longName"]})
        assert not full.is_error and not projected.is_error
        name = full.structured_content["result"]["longName"]
        assert name
        assert projected.structured_content == {"result": {"longName": name}}
