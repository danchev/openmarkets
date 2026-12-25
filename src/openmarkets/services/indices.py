"""Benchmark indices published once and routed over every enabled index source."""

from collections.abc import Mapping

from curl_cffi.requests import Session

from openmarkets.core.ports import MarketIndexSource
from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.registry import MARKET_INDICES_PORT
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.sources import check_index_quote, check_index_snapshot, open_source
from openmarkets.schemas.history import PriceSource
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class MarketIndexService(ServiceAdapter):
    """Provider-neutral benchmark index and volatility snapshots for the markets module."""

    def __init__(
        self,
        sources: Mapping[str, MarketIndexSource] | None = None,
        *,
        session: "Session | None" = None,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the MarketIndexService.

        Args:
            sources: Index sources by provider name, replacing registered implementations.
            session: HTTP session for requests.
        """
        super().__init__(runtime=runtime, session=session)
        self._sources: dict[str, MarketIndexSource] = {
            name: validate_provider_resources(source, runtime=runtime, session=session)
            for name, source in (sources or {}).items()
        }

    def index_source(self, tool_name: str, source: PriceSource | None) -> tuple[str, MarketIndexSource]:
        """Choose one enabled source; injected sources take precedence over registered ones."""
        name = self.resolve_source(tool_name, source)
        if name not in self._sources:
            self._sources[name] = open_source(MARKET_INDICES_PORT, name, session=self._session, runtime=self._runtime)
        return name, self._sources[name]

    @tool
    @service_cached(ttl=120.0)
    def get_global_indices(self, source: PriceSource | None = None) -> GlobalMarketSnapshot:
        """Retrieve the latest observed snapshot of major global equity benchmark indices.

        Includes US (S&P 500, Dow Jones, Nasdaq, Russell 2000), Europe (DAX 40, FTSE 100, CAC 40, Euro Stoxx 50),
        and Asia (Nikkei 225, Hang Seng) alongside CBOE VIX.

        Returns:
            GlobalMarketSnapshot with all international benchmark quotes.
        """
        name, repository = self.index_source("get_global_indices", source)
        return check_index_snapshot(repository.get_global_indices(), source=name)

    @tool
    @service_cached(ttl=60.0)
    def get_volatility_vix(self, source: PriceSource | None = None) -> GlobalIndexQuote:
        """Retrieve the latest observed quote for the CBOE Volatility Index (VIX / Wall Street Fear Gauge).

        Returns:
            GlobalIndexQuote with latest VIX index value and date.
        """
        name, repository = self.index_source("get_volatility_vix", source)
        return check_index_quote(repository.get_volatility_vix(), source=name, symbol="VIX")
