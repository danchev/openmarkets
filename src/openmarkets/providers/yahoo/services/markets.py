"""Service layer for market data operations.

Provides business logic for retrieving market summaries, market status,
and overall market performance data. Acts as an intermediary between
the MCP tools layer and repository layer.
"""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.providers.yahoo.repositories.markets import YFinanceMarketsRepository
from openmarkets.schemas.markets import (
    MarketStatus,
    MarketStatusRegion,
    MarketSummary,
    MarketType,
)
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class MarketsService(ServiceAdapter):
    """
    Service layer for market-related business logic.
    Provides methods to retrieve market summaries and session status.
    """

    def __init__(
        self,
        repository: YFinanceMarketsRepository | None = None,
        *,
        session: "Session | None" = None,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the MarketsService.

        Args:
            repository: Repository instance for YFinance market data.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceMarketsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceMarketsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    @service_cached(ttl=300.0)
    def get_market_summary(self, market: MarketType) -> MarketSummary:
        """
        Retrieve a summary of the overall market performance.

        Returns:
            dict: Market summary data.
        """
        return self.repository.get_market_summary(market=market)

    @tool
    @service_cached(ttl=300.0)
    def get_market_status(self, market: MarketStatusRegion) -> MarketStatus:
        """Retrieve the current US market session status and trading hours."""
        return self.repository.get_market_status(market=market)
