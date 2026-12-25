"""Repository adapter for Foreign Exchange (Forex) rates."""

from typing import Protocol

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation
from openmarkets.providers.wsj.client import decode_wsj_bars, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.schemas.forex import ForexHistory, ForexHistoryPoint, ForexQuote

MAJOR_FOREX_PAIRS: list[str] = [
    "EURUSD",
    "USDJPY",
    "GBPUSD",
    "AUDUSD",
    "USDCAD",
    "USDCHF",
    "USDCNY",
    "USDMXN",
    "USDINR",
]


class ForexRepository(Protocol):
    """Protocol defining Forex repository operations."""

    def get_forex_quote(self, pair: str) -> ForexQuote:
        """Fetch current or latest quote for a currency pair."""
        ...

    def get_forex_history(
        self,
        pair: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> ForexHistory:
        """Fetch historical timeseries for a currency pair."""
        ...

    def get_major_currencies(self) -> list[ForexQuote]:
        """Fetch quotes for all major global currency pairs."""
        ...

    def get_dollar_index_dxy(self) -> ForexQuote:
        """Fetch current US Dollar Index (DXY) quote."""
        ...


class WSJForexRepository(ProviderAdapter):
    """WSJ Michelangelo implementation of Forex repository."""

    @staticmethod
    def _normalize_pair(pair: str) -> str:
        normalized = pair.strip().upper().replace("/", "").replace("-", "")
        if not normalized:
            raise ValueError("Currency pair must not be empty")
        if normalized != "DXY" and len(normalized) != 6:
            raise ValueError("Currency pair must contain exactly two three-letter currency codes")
        return normalized

    @provider_operation
    def get_forex_history(
        self,
        pair: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> ForexHistory:
        """Fetch historical timeseries for a currency pair."""
        session = self.session
        normalized_pair = self._normalize_pair(pair)
        wsj_key, name, _, _ = resolve_wsj_key(normalized_pair)
        raw = fetch_wsj_timeseries(
            wsj_key=wsj_key,
            step=step,
            timeframe=timeframe,
            datatypes=["Open", "High", "Low", "Last"],
            session=session,
        )

        points = [decode_model(ForexHistoryPoint, row, "forex ForexHistoryPoint") for row in decode_wsj_bars(raw)]

        return ForexHistory(
            pair=normalized_pair,
            name=name,
            data_points=points,
        )

    @provider_operation
    def get_forex_quote(self, pair: str) -> ForexQuote:
        """Fetch current or latest quote for a currency pair."""
        history = self.get_forex_history(pair=pair, timeframe="D7", step="P1D")
        if not history.data_points:
            msg = f"No quote data available for currency pair '{pair}'"
            raise DataUnavailableError(msg)

        latest = history.data_points[-1]
        pair_upper = self._normalize_pair(pair)
        if len(pair_upper) == 6:
            base = pair_upper[:3]
            quote_curr = pair_upper[3:]
        else:
            base = pair_upper
            quote_curr = "USD"

        return ForexQuote(
            pair=pair_upper,
            name=history.name,
            rate=latest.close,
            date=latest.date,
            timestamp=latest.timestamp,
            base_currency=base,
            quote_currency=quote_curr,
        )

    @provider_operation
    def get_major_currencies(self) -> list[ForexQuote]:
        """Fetch quotes for all major global currency pairs."""
        return [self.get_forex_quote(pair) for pair in MAJOR_FOREX_PAIRS]

    @provider_operation
    def get_dollar_index_dxy(self) -> ForexQuote:
        """Fetch current US Dollar Index (DXY) quote."""
        return self.get_forex_quote("DXY")
