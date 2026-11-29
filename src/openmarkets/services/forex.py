"""Service providing Foreign Exchange (Forex) tools."""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.forex import ForexRepository, WSJForexRepository
from openmarkets.schemas.forex import ForexHistory, ForexQuote
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class ForexService(ServiceAdapter):
    """Service providing foreign exchange rates, currency pairs, and dollar index metrics."""

    def __init__(
        self,
        repository: ForexRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ) -> None:
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else WSJForexRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> ForexRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    @service_cached(ttl=300.0)
    def get_forex_quote(self, pair: str) -> ForexQuote:
        """Fetch current or latest foreign exchange quote for a currency pair.

        Args:
            pair: Currency pair symbol (e.g. ``EURUSD``, ``USDJPY``, ``GBPUSD``, ``AUDUSD``, ``USDCAD``, ``USDCHF``).

        Returns:
            Real-time or latest exchange rate with timestamp and currency breakdown.
        """
        return self.repository.get_forex_quote(pair=pair)

    @tool
    @service_cached(ttl=300.0)
    def get_forex_history(
        self,
        pair: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> ForexHistory:
        """Fetch historical timeseries exchange rate bars for a currency pair.

        Args:
            pair: Currency pair symbol (e.g. ``EURUSD``, ``USDJPY``).
            timeframe: Timespan duration (e.g. ``D7``, ``P1M``, ``P3M``, ``P1Y``, ``P5Y``, ``all``).
            step: Bar step frequency (e.g. ``P1D``, ``PT1M``).

        Returns:
            Historical OHLC exchange rate bars.
        """
        return self.repository.get_forex_history(
            pair=pair,
            timeframe=timeframe,
            step=step,
        )

    @tool
    @service_cached(ttl=300.0)
    def get_major_currencies(self) -> list[ForexQuote]:
        """Fetch real-time snapshot quotes for all major global currency pairs.

        Covers EUR/USD, USD/JPY, GBP/USD, AUD/USD, USD/CAD, USD/CHF, USD/CNY, USD/MXN, and USD/INR.

        Returns:
            List of major currency pair quotes.
        """
        return self.repository.get_major_currencies()

    @tool
    @service_cached(ttl=300.0)
    def get_dollar_index_dxy(self) -> ForexQuote:
        """Fetch current US Dollar Index (DXY) quote.

        The US Dollar Index measures the value of the US dollar relative to a basket of major foreign currencies.

        Returns:
            Current DXY index quote.
        """
        return self.repository.get_dollar_index_dxy()


forex_service = ForexService()
