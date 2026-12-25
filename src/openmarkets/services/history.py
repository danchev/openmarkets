"""Price history published once and routed over every enabled history source."""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Interval, Period, Ticker
from openmarkets.repositories.history import PriceHistoryRepository
from openmarkets.schemas.history import PriceHistory, PriceSource
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class PriceHistoryService(ServiceAdapter):
    """Provider-neutral OHLCV history for the stock module."""

    def __init__(
        self,
        history_repository: PriceHistoryRepository | None = None,
        *,
        session: "Session | None" = None,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the PriceHistoryService.

        Args:
            history_repository: Router over the registered history sources.
            session: HTTP session for requests.
        """
        super().__init__(runtime=runtime, session=session)
        self._history_repository = validate_provider_resources(
            history_repository
            if history_repository is not None
            else PriceHistoryRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def history_repository(self) -> PriceHistoryRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._history_repository

    @tool
    @service_cached(ttl=300.0)
    def get_history(
        self,
        ticker: Ticker,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        """Retrieve daily or intraday OHLCV with explicit source and adjustment metadata.

        Prefer Yahoo when enabled. Set extended_hours for pre/post-market bars.
        adjusted requests split-and-dividend-adjusted Yahoo prices; WSJ rejects
        that option. Provider-native prices need not agree across sources.
        """
        return self.history_repository.get_history(
            ticker,
            period,
            interval,
            source=self.resolve_source("get_history", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )
