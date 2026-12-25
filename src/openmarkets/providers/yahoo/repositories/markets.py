"""Yahoo market summaries, session status, and benchmark index observations."""

from datetime import datetime, timezone
from typing import cast

from openmarkets.core.exceptions import DataUnavailableError, OpenMarketsException
from openmarkets.core.ports import BENCHMARKS
from openmarkets.core.provider import ProviderAdapter, decode_model
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository
from openmarkets.schemas.markets import (
    GlobalIndexQuote,
    GlobalMarketSnapshot,
    MarketStatus,
    MarketStatusRegion,
    MarketSummary,
    SummaryEntry,
)

# Yahoo symbols for the canonical benchmark aliases.
YAHOO_BENCHMARK_SYMBOLS = {
    "SP500": "^GSPC",
    "DJIA": "^DJI",
    "NASDAQ": "^IXIC",
    "RUSSELL2000": "^RUT",
    "DAX": "^GDAXI",
    "FTSE100": "^FTSE",
    "CAC40": "^FCHI",
    "EUROSTOXX50": "^STOXX50E",
    "NIKKEI225": "^N225",
    "HANGSENG": "^HSI",
    "VIX": "^VIX",
}
# The canonical basket with Yahoo's symbols: (alias, Yahoo symbol, name, region).
YAHOO_BENCHMARKS = tuple((alias, YAHOO_BENCHMARK_SYMBOLS[alias], name, region) for alias, name, region in BENCHMARKS)


class YFinanceMarketsRepository(ProviderAdapter):
    """Repository for accessing market data from yfinance.

    Infrastructure layer: encapsulates yfinance dependency.
    """

    @yahoo_operation
    def get_market_summary(self, market: str) -> MarketSummary:
        """Retrieve market summary data.

        Args:
            market: Market identifier.

        Returns:
            Market summary data.
        """
        import yfinance as yf

        session = self.session
        market_obj = yf.Market(market, session=session)
        summary = market_obj.summary
        return MarketSummary(
            summary={k: decode_model(SummaryEntry, v, "markets SummaryEntry") for k, v in summary.items()}
        )

    @yahoo_operation
    def get_market_status(self, market: str) -> MarketStatus:
        """Retrieve session status for a supported region."""
        import yfinance as yf

        region = MarketStatusRegion(market)
        status = yf.Market(region.value, session=self.session).status
        if status is None:
            raise DataUnavailableError(f"No market session status available for {region.value}.")
        return decode_model(MarketStatus, status, "markets MarketStatus")

    def _benchmark_quote(self, alias: str, symbol: str, name: str, region: str) -> GlobalIndexQuote:
        history = YahooHistoryRepository(session=self._session, runtime=self._runtime).get_history(symbol, "5d", "1d")
        latest = next(point for point in reversed(history.data_points) if point.close is not None)
        return GlobalIndexQuote(
            symbol=alias,
            name=name,
            region=region,
            value=cast(float, latest.close),
            unit="Index",
            date=latest.date.date().isoformat(),
            source="yahoo",
            adjustment="yahoo_split_adjusted",
        )

    def get_global_indices(self) -> GlobalMarketSnapshot:
        quotes = []
        errors = {}
        for alias, name, region in BENCHMARKS:
            try:
                quotes.append(self._benchmark_quote(alias, YAHOO_BENCHMARK_SYMBOLS[alias], name, region))
            except OpenMarketsException as exc:
                errors[alias] = type(exc).__name__
        if not quotes:
            raise DataUnavailableError("No global index observations are available.")
        return GlobalMarketSnapshot(
            source="yahoo",
            adjustment="yahoo_split_adjusted",
            as_of=datetime.now(timezone.utc).isoformat(),
            indices=quotes,
            component_errors=errors,
            missing_symbols=[alias for alias, _, _ in BENCHMARKS if alias not in {quote.symbol for quote in quotes}],
        )

    def get_volatility_vix(self) -> GlobalIndexQuote:
        return self._benchmark_quote("VIX", "^VIX", "CBOE Volatility Index (VIX)", "US")
