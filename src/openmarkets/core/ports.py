"""Contracts that several providers can implement for one published tool.

A provider registers an implementation with a ``SourceContribution``. A source
derives from ``ProviderAdapter`` and is constructed as
``Source(session=..., runtime=...)``. Core routed services choose one enabled
source per request and never switch sources after a failure.
"""

from typing import Protocol

from openmarkets.core.types import Interval, Period
from openmarkets.schemas.history import PriceHistory
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot

# Canonical benchmark basket (alias, name, region). Each source maps these
# public aliases to its own symbols; a change of source keeps the basket.
BENCHMARKS: tuple[tuple[str, str, str], ...] = (
    ("SP500", "S&P 500 Index", "US"),
    ("DJIA", "Dow Jones Industrial Average", "US"),
    ("NASDAQ", "Nasdaq Composite Index", "US"),
    ("RUSSELL2000", "Russell 2000 Index", "US"),
    ("DAX", "DAX 40 Index", "Europe"),
    ("FTSE100", "FTSE 100 Index", "Europe"),
    ("CAC40", "CAC 40 Index", "Europe"),
    ("EUROSTOXX50", "Euro Stoxx 50 Index", "Europe"),
    ("NIKKEI225", "Nikkei 225 Index", "Asia"),
    ("HANGSENG", "Hang Seng Index", "Asia"),
    ("VIX", "CBOE Volatility Index (VIX)", "US"),
)


class PriceHistorySource(Protocol):
    """Port ``price_history``: one provider's normalized OHLCV history.

    Report the provider name in ``source`` and an ``adjustment`` policy that
    begins with that name. Raise ValueError for unsupported options.
    """

    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory: ...


class MarketIndexSource(Protocol):
    """Port ``market_indices``: latest observations for the benchmark basket."""

    def get_global_indices(self) -> GlobalMarketSnapshot: ...

    def get_volatility_vix(self) -> GlobalIndexQuote: ...
