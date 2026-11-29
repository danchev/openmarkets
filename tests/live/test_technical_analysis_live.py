"""Real Yahoo Finance API tests for TechnicalAnalysisService.

This service had zero coverage at the service layer before this file - the
existing test_services_technical_analysis.py file (despite its name) only
ever calls YFinanceTechnicalAnalysisRepository directly, never the service.
"""

from openmarkets.services.technical_analysis import TechnicalAnalysisService
from tests.live.conftest import STABLE_TICKER


def test_get_technical_indicators_against_real_api():
    result = TechnicalAnalysisService().get_technical_indicators(STABLE_TICKER)

    assert result["current_price"] > 0
    assert result["fifty_two_week_high"] >= result["fifty_two_week_low"]


def test_get_volatility_metrics_against_real_api():
    result = TechnicalAnalysisService().get_volatility_metrics(STABLE_TICKER)

    assert result["annualized_volatility"] >= 0
    assert 0 <= result["positive_days_percentage"] <= 100


def test_get_support_resistance_levels_against_real_api():
    result = TechnicalAnalysisService().get_support_resistance_levels(STABLE_TICKER)

    assert result["current_price"] > 0
    assert isinstance(result["resistance_levels"], list)
    assert isinstance(result["support_levels"], list)


def test_wsj_sma_source_live():
    from openmarkets.schemas.technical_analysis import IndicatorSeries
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ SMA"):
        svc = TechnicalAnalysisService()
        sma = svc.get_sma(STABLE_TICKER, window=50, period="1y", source="wsj")
        assert isinstance(sma, IndicatorSeries)
        assert sma.symbol == STABLE_TICKER
        assert sma.indicator == "SMA"
        assert len(sma.data_points) > 0
        assert sma.data_points[-1].value > 0


def test_wsj_ema_source_live():
    from openmarkets.schemas.technical_analysis import IndicatorSeries
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ EMA"):
        svc = TechnicalAnalysisService()
        ema = svc.get_ema(STABLE_TICKER, window=20, period="1y", source="wsj")
        assert isinstance(ema, IndicatorSeries)
        assert ema.indicator == "EMA"
        assert len(ema.data_points) > 0
        assert ema.data_points[-1].value > 0


def test_wsj_rsi_source_live():
    from openmarkets.schemas.technical_analysis import IndicatorSeries
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ RSI"):
        svc = TechnicalAnalysisService()
        rsi = svc.get_rsi(STABLE_TICKER, window=14, period="1y", source="wsj")
        assert isinstance(rsi, IndicatorSeries)
        assert rsi.indicator == "RSI"
        assert len(rsi.data_points) > 0
        assert 0 <= rsi.data_points[-1].value <= 100


def test_wsj_macd_source_live():
    from openmarkets.schemas.technical_analysis import MACDSeries
    from tests.live.conftest import tolerate_network_errors

    with tolerate_network_errors("WSJ MACD"):
        svc = TechnicalAnalysisService()
        macd = svc.get_macd(STABLE_TICKER, source="wsj")
        assert isinstance(macd, MACDSeries)
        assert macd.symbol == STABLE_TICKER
        assert len(macd.data_points) > 0
        assert macd.data_points[-1].price > 0
