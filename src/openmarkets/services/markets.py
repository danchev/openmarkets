"""Service layer for market data operations.

Provides business logic for retrieving market summaries, market status,
and overall market performance data. Acts as an intermediary between
the MCP tools layer and repository layer.
"""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.markets import WSJMarketsRepository, YFinanceMarketsRepository
from openmarkets.schemas.history import PriceSource
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot, MarketStatus, MarketSummary, MarketType
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class MarketsService(ServiceAdapter):
    """
    Service layer for market-related business logic.
    Provides methods to retrieve market summaries, indices data, and sector performance.
    """

    def __init__(
        self,
        repository: YFinanceMarketsRepository | None = None,
        wsj_repository: WSJMarketsRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the MarketsService.

        Args:
            repository: Repository instance for YFinance market data.
            wsj_repository: Repository instance for WSJ global indices and volatility data.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceMarketsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )
        self._wsj_repository = validate_provider_resources(
            wsj_repository if wsj_repository is not None else WSJMarketsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceMarketsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @property
    def wsj_repository(self) -> WSJMarketsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._wsj_repository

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
    def get_market_status(self, market: MarketType) -> MarketStatus:
        """
        Retrieve the current status of major market indices.

        Returns:
            dict: Market indices status data.
        """
        return self.repository.get_market_status(market=market)

    @tool
    @service_cached(ttl=120.0)
    def get_global_indices(self, source: PriceSource | None = None) -> GlobalMarketSnapshot:
        """Retrieve the latest observed snapshot of major global equity benchmark indices.

        Includes US (S&P 500, Dow Jones, Nasdaq, Russell 2000), Europe (DAX 40, FTSE 100, CAC 40, Euro Stoxx 50),
        and Asia (Nikkei 225, Hang Seng) alongside CBOE VIX.

        Returns:
            GlobalMarketSnapshot with all international benchmark quotes.
        """
        repository = (
            self.wsj_repository if self.resolve_source("get_global_indices", source) == "wsj" else self.repository
        )
        return repository.get_global_indices()

    @tool
    @service_cached(ttl=60.0)
    def get_volatility_vix(self, source: PriceSource | None = None) -> GlobalIndexQuote:
        """Retrieve the latest observed quote for the CBOE Volatility Index (VIX / Wall Street Fear Gauge).

        Returns:
            GlobalIndexQuote with latest VIX index value and date.
        """
        repository = (
            self.wsj_repository if self.resolve_source("get_volatility_vix", source) == "wsj" else self.repository
        )
        return repository.get_volatility_vix()


markets_service = MarketsService()
