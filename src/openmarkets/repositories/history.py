"""One history contract routed over the sources that providers register."""

from typing import TYPE_CHECKING, Protocol

from openmarkets._compat import moved_attributes
from openmarkets.core.ports import PriceHistorySource
from openmarkets.core.provider import ProviderAdapter
from openmarkets.core.registry import PRICE_HISTORY_PORT
from openmarkets.core.sources import check_price_history, open_source, select_source
from openmarkets.core.types import Interval, Period
from openmarkets.schemas.history import PriceHistory, PriceSource

if TYPE_CHECKING:
    from openmarkets.providers.wsj.repositories.history import WSJ_INTERVALS as WSJ_INTERVALS
    from openmarkets.providers.wsj.repositories.history import WSJ_PERIODS as WSJ_PERIODS
    from openmarkets.providers.wsj.repositories.history import WSJHistoryRepository as WSJHistoryRepository
    from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository as YahooHistoryRepository
    from openmarkets.providers.yahoo.repositories.history import yahoo_history_records as yahoo_history_records

__all__ = [
    "HistoryReader",
    "PriceHistoryRepository",
    "WSJHistoryRepository",
    "WSJ_INTERVALS",
    "WSJ_PERIODS",
    "YahooHistoryRepository",
    "yahoo_history_records",
]


class HistoryReader(Protocol):
    """Read chronological history with at least one usable closing price.

    The reader owns source selection, acquisition, and normalization. Omitted
    sources select a preferred enabled provider; failures never switch sources.
    """

    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory: ...


class PriceHistoryRepository(ProviderAdapter):
    """Route a request once; failures never cause a silent source substitution."""

    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        if not ticker.strip():
            raise ValueError("Ticker must not be empty")
        source = select_source(PRICE_HISTORY_PORT, source, self._runtime, subject="price history")
        adapter: PriceHistorySource = open_source(
            PRICE_HISTORY_PORT, source, session=self._session, runtime=self._runtime
        )
        return check_price_history(
            adapter.get_history(
                ticker=ticker, period=period, interval=interval, extended_hours=extended_hours, adjusted=adjusted
            ),
            source=source,
            ticker=ticker,
            period=period,
            interval=interval,
            extended_hours=extended_hours,
            adjusted=adjusted,
        )


# Provider implementations moved to their provider packages.
if not TYPE_CHECKING:  # Type checkers would otherwise accept any name from this module.
    __getattr__ = moved_attributes(
        __name__,
        {
            "YahooHistoryRepository": "openmarkets.providers.yahoo.repositories.history",
            "yahoo_history_records": "openmarkets.providers.yahoo.repositories.history",
            "WSJHistoryRepository": "openmarkets.providers.wsj.repositories.history",
            "WSJ_PERIODS": "openmarkets.providers.wsj.repositories.history",
            "WSJ_INTERVALS": "openmarkets.providers.wsj.repositories.history",
        },
    )
