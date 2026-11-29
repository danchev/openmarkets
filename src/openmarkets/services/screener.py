"""Service layer for the yfinance screener API (added in yfinance 1.3.0).

Provides business logic for screening equities, ETFs and mutual funds
against predefined criteria. Acts as an intermediary between the MCP
tools layer and repository layer.
"""

from typing import Annotated

from curl_cffi.requests import Session
from pydantic import Field

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.screener import PredefinedScreen, YFinanceScreenerRepository
from openmarkets.schemas.screener import ScreenerResult
from openmarkets.services.adapter import ServiceAdapter
from openmarkets.services.utils import tool


class ScreenerService(ServiceAdapter):
    """
    Service layer for screener-related business logic.

    Unlike every other tool in this project, which takes a known
    ticker/sector/industry, search_screener_matches() discovers instruments
    matching criteria rather than looking up something already identified.
    """

    def __init__(
        self,
        repository: YFinanceScreenerRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the ScreenerService.

        Args:
            repository: Repository instance for data access. Defaults to YFinanceScreenerRepository.
            session: HTTP session for requests. Defaults to the shared process-wide session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceScreenerRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceScreenerRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    def search_screener_matches(
        self,
        query: PredefinedScreen,
        count: Annotated[int, Field(ge=1, le=250)] = 25,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> ScreenerResult:
        """
        Run a predefined screener query to discover matching equities, ETFs or
        mutual funds - for example the current day's top gainers, the most
        actively traded stocks, or top-performing ETFs.

        Args:
            query (str): Name of a predefined screen. One of: aggressive_small_caps,
                bond_etfs, conservative_foreign_funds, day_gainers, day_losers,
                growth_technology_stocks, high_yield_bond, most_actives,
                most_shorted_stocks, portfolio_anchors, small_cap_gainers,
                solid_large_growth_funds, solid_midcap_growth_funds, technology_etfs,
                top_etfs_us, top_mutual_funds, top_performing_etfs,
                undervalued_growth_stocks, undervalued_large_caps.
            count (int, optional): Maximum number of results to return. Defaults to 25.
                Must be positive; Yahoo caps this at 250.
            offset (int, optional): Number of results to skip, for pagination. Defaults to 0.
                Must be non-negative.

        Returns:
            ScreenerResult: Matching instruments and the total match count.

        Raises:
            ValueError: If query is unknown, or count/offset is out of range.
        """
        return self.repository.screen(query, count=count, offset=offset)


screener_service = ScreenerService()
