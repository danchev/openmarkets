"""Repository layer for physical commodities and futures data access."""

from typing import Protocol

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation
from openmarkets.providers.wsj.client import decode_wsj_bars, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.schemas.commodities import (
    CommodityHistory,
    CommodityHistoryPoint,
    CommodityQuote,
)

ENERGY_SYMBOLS = ["CRUDE_OIL", "BRENT_CRUDE", "NATURAL_GAS", "GASOLINE", "HEATING_OIL"]
METALS_SYMBOLS = ["GOLD", "SILVER", "COPPER", "PLATINUM", "PALLADIUM"]
AGRICULTURE_SYMBOLS = ["WHEAT", "CORN", "SOYBEANS", "COFFEE", "SUGAR"]
LIVESTOCK_SYMBOLS = ["LIVE_CATTLE", "FEEDER_CATTLE", "LEAN_HOGS"]
SOFTS_SYMBOLS = ["COFFEE", "SUGAR", "COCOA", "COTTON"]


class CommoditiesRepository(Protocol):
    """Structural type for commodities and futures data access."""

    def get_commodity_history(
        self,
        symbol: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> CommodityHistory: ...

    def get_commodity_quote(self, symbol: str) -> CommodityQuote: ...

    def get_energy_quotes(self) -> list[CommodityQuote]: ...

    def get_metals_quotes(self) -> list[CommodityQuote]: ...

    def get_agriculture_quotes(self) -> list[CommodityQuote]: ...

    def get_livestock_quotes(self) -> list[CommodityQuote]: ...

    def get_softs_quotes(self) -> list[CommodityQuote]: ...


class WSJCommoditiesRepository(ProviderAdapter):
    """Commodities repository backed by WSJ Michelangelo API."""

    @provider_operation
    def get_commodity_history(
        self,
        symbol: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> CommodityHistory:
        """Fetch historical price timeseries for a commodity."""
        session = self.session
        wsj_key, name, exchange, unit = resolve_wsj_key(symbol)
        raw = fetch_wsj_timeseries(
            wsj_key=wsj_key,
            step=step,
            timeframe=timeframe,
            datatypes=["Open", "High", "Low", "Last"],
            session=session,
        )

        points = [
            decode_model(CommodityHistoryPoint, row, "commodities CommodityHistoryPoint")
            for row in decode_wsj_bars(raw)
        ]

        return CommodityHistory(
            symbol=symbol.upper(),
            name=name,
            exchange=exchange,
            unit=unit,
            data_points=points,
        )

    @provider_operation
    def get_commodity_quote(self, symbol: str) -> CommodityQuote:
        """Fetch latest quote for a commodity."""
        history = self.get_commodity_history(symbol=symbol, timeframe="D7", step="P1D")
        if not history.data_points:
            raise DataUnavailableError(f"No quote data available for commodity '{symbol}'.")

        latest = history.data_points[-1]
        return CommodityQuote(
            symbol=symbol.upper(),
            name=history.name,
            exchange=history.exchange,
            unit=history.unit,
            price=latest.close,
            date=latest.date,
        )

    @provider_operation
    def get_energy_quotes(self) -> list[CommodityQuote]:
        """Fetch quotes for major energy commodities."""
        return [self.get_commodity_quote(sym) for sym in ENERGY_SYMBOLS]

    @provider_operation
    def get_metals_quotes(self) -> list[CommodityQuote]:
        """Fetch quotes for major precious and industrial metals."""
        return [self.get_commodity_quote(sym) for sym in METALS_SYMBOLS]

    @provider_operation
    def get_agriculture_quotes(self) -> list[CommodityQuote]:
        """Fetch quotes for major agricultural commodities."""
        return [self.get_commodity_quote(sym) for sym in AGRICULTURE_SYMBOLS]

    @provider_operation
    def get_livestock_quotes(self) -> list[CommodityQuote]:
        """Fetch quotes for major livestock commodities (Live Cattle, Feeder Cattle, Lean Hogs)."""
        return [self.get_commodity_quote(sym) for sym in LIVESTOCK_SYMBOLS]

    @provider_operation
    def get_softs_quotes(self) -> list[CommodityQuote]:
        """Fetch quotes for soft commodities (Coffee, Sugar, Cocoa, Cotton)."""
        return [self.get_commodity_quote(sym) for sym in SOFTS_SYMBOLS]
