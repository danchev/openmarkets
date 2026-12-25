"""Real WSJ Michelangelo API tests for CommoditiesService."""

import pytest

from openmarkets.providers.greenmarkets.service import FertilizerService
from openmarkets.providers.wsj.services.commodities import CommoditiesService
from openmarkets.schemas.commodities import CommodityHistory, CommodityQuote
from tests.live.conftest import tolerate_network_errors


def test_get_commodity_quote_live():
    with tolerate_network_errors("WSJ Crude Oil Quote"):
        svc = CommoditiesService()
        quote = svc.get_commodity_quote("CRUDE_OIL")

        assert isinstance(quote, CommodityQuote)
        assert quote.symbol == "CRUDE_OIL"
        assert quote.price > 0
        assert quote.unit == "USD/bbl"


def test_get_gold_quote_live():
    with tolerate_network_errors("WSJ Gold Quote"):
        svc = CommoditiesService()
        quote = svc.get_commodity_quote("GOLD")

        assert isinstance(quote, CommodityQuote)
        assert quote.symbol == "GOLD"
        assert quote.price > 0
        assert quote.unit == "USD/troy oz"


def test_get_energy_prices_live():
    with tolerate_network_errors("WSJ Energy Prices"):
        svc = CommoditiesService()
        quotes = svc.get_energy_prices()

        assert isinstance(quotes, list)
        assert len(quotes) == 5
        assert any(q.symbol == "CRUDE_OIL" and q.price > 0 for q in quotes)
        assert any(q.symbol == "BRENT_CRUDE" and q.price > 0 for q in quotes)


@pytest.mark.parametrize(
    "method,symbols",
    [
        ("get_metals_prices", {"GOLD", "SILVER", "COPPER", "PLATINUM", "PALLADIUM"}),
        ("get_agriculture_prices", {"WHEAT", "CORN", "SOYBEANS", "COFFEE", "SUGAR"}),
        ("get_livestock_prices", {"LIVE_CATTLE", "FEEDER_CATTLE", "LEAN_HOGS"}),
        ("get_softs_prices", {"COFFEE", "SUGAR", "COCOA", "COTTON"}),
    ],
)
def test_remaining_commodity_baskets_live(method, symbols):
    quotes = getattr(CommoditiesService(), method)()
    assert {quote.symbol for quote in quotes} == symbols
    assert all(quote.price > 0 and quote.unit and quote.date for quote in quotes)
    assert all(quote.source == "wsj" and quote.adjustment == "wsj_native" for quote in quotes)


def test_get_commodity_history_live():
    with tolerate_network_errors("WSJ Wheat History"):
        svc = CommoditiesService()
        history = svc.get_commodity_history("WHEAT", timeframe="P1M", step="P1D")

        assert isinstance(history, CommodityHistory)
        assert history.symbol == "WHEAT"
        assert len(history.data_points) > 0
        assert all(pt.close > 0 for pt in history.data_points)


def test_get_fertilizer_index_live():
    from openmarkets.schemas.commodities import FertilizerIndexSeries

    with tolerate_network_errors("Green Markets Fertilizer Index"):
        svc = FertilizerService()
        series = svc.get_fertilizer_price_index()

        assert isinstance(series, FertilizerIndexSeries)
        assert series.latest_price > 0
        assert len(series.data_points) > 50
        assert series.data_points[-1].price_index > 0
