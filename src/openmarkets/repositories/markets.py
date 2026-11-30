"""Repository layer for market data operations.

Provides abstractions and implementations for fetching market summaries,
market status, and related market-level information.
"""

import logging
from datetime import datetime, timezone
from typing import cast

from openmarkets.core.exceptions import DataUnavailableError, OpenMarketsException
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation, yahoo_operation
from openmarkets.core.wsj import decode_wsj_series, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.repositories.history import YahooHistoryRepository
from openmarkets.schemas.markets import (
    GlobalIndexQuote,
    GlobalMarketSnapshot,
    MarketStatus,
    MarketStatusRegion,
    MarketSummary,
    SummaryEntry,
)

logger = logging.getLogger(__name__)


# Canonical benchmark identities and Yahoo symbols. Provider-specific requests
# preserve these public aliases; a change of source does not change the basket.
BENCHMARKS = (
    ("SP500", "^GSPC", "S&P 500 Index", "US"),
    ("DJIA", "^DJI", "Dow Jones Industrial Average", "US"),
    ("NASDAQ", "^IXIC", "Nasdaq Composite Index", "US"),
    ("RUSSELL2000", "^RUT", "Russell 2000 Index", "US"),
    ("DAX", "^GDAXI", "DAX 40 Index", "Europe"),
    ("FTSE100", "^FTSE", "FTSE 100 Index", "Europe"),
    ("CAC40", "^FCHI", "CAC 40 Index", "Europe"),
    ("EUROSTOXX50", "^STOXX50E", "Euro Stoxx 50 Index", "Europe"),
    ("NIKKEI225", "^N225", "Nikkei 225 Index", "Asia"),
    ("HANGSENG", "^HSI", "Hang Seng Index", "Asia"),
    ("VIX", "^VIX", "CBOE Volatility Index (VIX)", "US"),
)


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
        for alias, symbol, name, region in BENCHMARKS:
            try:
                quotes.append(self._benchmark_quote(alias, symbol, name, region))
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
            missing_symbols=[alias for alias, _, _, _ in BENCHMARKS if alias not in {quote.symbol for quote in quotes}],
        )

    def get_volatility_vix(self) -> GlobalIndexQuote:
        return self._benchmark_quote("VIX", "^VIX", "CBOE Volatility Index (VIX)", "US")


class WSJMarketsRepository(ProviderAdapter):
    """Repository for global benchmark equity indices and volatility gauges from WSJ."""

    GLOBAL_INDICES = [(alias, region) for alias, _, _, region in BENCHMARKS]

    @provider_operation
    def get_global_indices(self) -> GlobalMarketSnapshot:
        """Retrieve latest snapshot of major global benchmark indices."""
        session = self.session
        quotes: list[GlobalIndexQuote] = []
        component_errors: dict[str, str] = {}
        as_of = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        for symbol, region in self.GLOBAL_INDICES:
            wsj_key, name, _, unit = resolve_wsj_key(symbol)
            try:
                raw = fetch_wsj_timeseries(
                    wsj_key=wsj_key,
                    step="P1D",
                    timeframe="D5",
                    datatypes=["Last"],
                    session=session,
                )
                ticks, dp = decode_wsj_series(raw, fields=("Last",))
                for ts, vals in reversed(list(zip(ticks, dp, strict=False))):
                    if vals and vals[0] is not None:
                        dt_str = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                        quotes.append(
                            GlobalIndexQuote(
                                symbol=symbol,
                                name=name,
                                region=region,
                                value=round(float(vals[0]), 2),
                                unit=unit,
                                date=dt_str,
                            )
                        )
                        break
            except OpenMarketsException as exc:
                component_errors[symbol] = type(exc).__name__
                logger.warning("Unable to retrieve WSJ index %s: %s", symbol, exc)
                continue

        if not quotes:
            raise DataUnavailableError("No global index observations are available.")
        return GlobalMarketSnapshot(
            as_of=as_of,
            indices=quotes,
            component_errors=component_errors,
            missing_symbols=[
                symbol for symbol, _ in self.GLOBAL_INDICES if symbol not in {quote.symbol for quote in quotes}
            ],
        )

    @provider_operation
    def get_volatility_vix(self) -> GlobalIndexQuote:
        """Retrieve the latest observed daily CBOE Volatility Index level."""
        session = self.session
        wsj_key, name, _, unit = resolve_wsj_key("VIX")
        raw = fetch_wsj_timeseries(
            wsj_key=wsj_key,
            step="P1D",
            timeframe="D5",
            datatypes=["Last"],
            session=session,
        )
        ticks, dp = decode_wsj_series(raw, fields=("Last",))
        for ts, vals in reversed(list(zip(ticks, dp, strict=False))):
            if vals and vals[0] is not None:
                dt_str = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                return GlobalIndexQuote(
                    symbol="VIX",
                    name=name,
                    region="US",
                    value=round(float(vals[0]), 2),
                    unit=unit,
                    date=dt_str,
                )

        raise DataUnavailableError("Could not retrieve VIX index from WSJ")
