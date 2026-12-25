"""Service providing AssetFeed post counts and sentiment."""

from curl_cffi.requests import Session
from mcp.server.mcpserver.exceptions import ToolError

from openmarkets.core.exceptions import OpenMarketsException
from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.assetfeed import AssetFeedAPIRepository, AssetFeedRepository
from openmarkets.schemas.assetfeed import AssetClass, AssetFeedDays, AssetFeedSeries, SeriesKind
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class AssetFeedService(ServiceAdapter):
    """Daily counts of posts about an asset and their sentiment."""

    def __init__(
        self,
        repository: AssetFeedRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ) -> None:
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else AssetFeedAPIRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> AssetFeedRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    def _series(
        self, identifier: str, asset_class: AssetClass, kind: SeriesKind, days: AssetFeedDays
    ) -> AssetFeedSeries:
        try:
            return self.repository.get_series(identifier, asset_class, kind, days)
        except (OpenMarketsException, ValueError) as exc:
            # The SDK hides other exception text; the user needs to see what to fix.
            raise ToolError(str(exc)) from exc

    @tool
    @service_cached(ttl=3600.0)
    def get_asset_mentions(self, identifier: str, asset_class: AssetClass, days: AssetFeedDays = 7) -> AssetFeedSeries:
        """Get the daily number of posts mentioning an asset, from AssetFeed.

        Days are UTC and can arrive late, so read the dates. A null value means no reading, not zero.
        These are post counts, not prices or a trading signal.

        Args:
            identifier: Stock or ETF ticker (AAPL), crypto or commodity slug (bitcoin), or forex pair (EUR-USD).
            asset_class: One of stock, etf, crypto, forex, commodity.
            days: Length of the daily series (default 7).

        Returns:
            The daily series and the most recent day that has a value.
        """
        return self._series(identifier, asset_class, "mentions", days)

    @tool
    @service_cached(ttl=3600.0)
    def get_asset_sentiment(self, identifier: str, asset_class: AssetClass, days: AssetFeedDays = 7) -> AssetFeedSeries:
        """Get the daily sentiment of posts about an asset, from AssetFeed.

        Scale: 0 is very bearish, 100 very bullish. Days are UTC and can arrive late, so read the dates.
        A null value is a day with too few posts to tell, not zero. This is not a trading signal.

        Args:
            identifier: Stock or ETF ticker (AAPL), crypto or commodity slug (bitcoin), or forex pair (EUR-USD).
            asset_class: One of stock, etf, crypto, forex, commodity.
            days: Length of the daily series (default 7).

        Returns:
            The daily series and the most recent day that has a value.
        """
        return self._series(identifier, asset_class, "index", days)
