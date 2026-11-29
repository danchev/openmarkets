"""Service layer for stock analysis operations.

Provides business logic layer for retrieving analyst recommendations,
earnings estimates, revenue estimates, growth projections, and price targets.
Acts as an intermediary between the MCP tools layer and repository layer.
"""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Ticker
from openmarkets.repositories.analysis import YFinanceAnalysisRepository
from openmarkets.schemas.analysis import (
    AnalystPriceTargets,
    AnalystRecommendation,
    AnalystRecommendationChange,
    EarningsEstimate,
    EPSTrend,
    FullAnalysis,
    GrowthEstimates,
    RevenueEstimate,
)
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class AnalysisService(ServiceAdapter):
    """
    Application service for analysis use cases.
    Provides methods to retrieve analyst recommendations, estimates, trends, and price targets for a given ticker.
    """

    def __init__(
        self,
        repository: YFinanceAnalysisRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the AnalysisService.

        Args:
            repository: Repository instance for data access. Defaults to YFinanceAnalysisRepository.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceAnalysisRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceAnalysisRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    @service_cached(ttl=300.0)
    def get_analyst_recommendations(self, ticker: Ticker) -> list[AnalystRecommendation]:
        """
        Retrieve analyst recommendations for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Analyst recommendations data from the repository.
        """
        return self.repository.get_analyst_recommendations(ticker)

    @tool
    def get_recommendation_changes(self, ticker: Ticker) -> list[AnalystRecommendationChange]:
        """
        Retrieve changes in analyst recommendations for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Recommendation changes data from the repository.
        """
        return self.repository.get_recommendation_changes(ticker)

    @tool
    def get_revenue_estimates(self, ticker: Ticker) -> list[RevenueEstimate]:
        """
        Retrieve revenue estimates for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Revenue estimates data from the repository.
        """
        return self.repository.get_revenue_estimates(ticker)

    @tool
    def get_earnings_estimates(self, ticker: Ticker) -> list[EarningsEstimate]:
        """
        Retrieve earnings estimates for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Earnings estimates data from the repository.
        """
        return self.repository.get_earnings_estimates(ticker)

    @tool
    def get_growth_estimates(self, ticker: Ticker) -> list[GrowthEstimates]:
        """
        Retrieve growth estimates for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Growth estimates data from the repository.
        """
        return self.repository.get_growth_estimates(ticker)

    @tool
    def get_eps_trends(self, ticker: Ticker) -> list[EPSTrend]:
        """
        Retrieve EPS (Earnings Per Share) trends for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: EPS trends data from the repository.
        """
        return self.repository.get_eps_trends(ticker)

    @tool
    def get_price_targets(self, ticker: Ticker) -> AnalystPriceTargets:
        """
        Retrieve price targets for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Price targets data from the repository.
        """
        return self.repository.get_price_targets(ticker)

    @tool
    def get_full_analysis(self, ticker: Ticker) -> FullAnalysis:
        """
        Retrieve a full analysis report for a given ticker, aggregating all available analysis data.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            FullAnalysis: All analysis data for the ticker.
        """
        return FullAnalysis(
            **self.gather(
                {
                    "recommendations": lambda: self.repository.get_analyst_recommendations(ticker),
                    "recommendation_changes": lambda: self.repository.get_recommendation_changes(ticker),
                    "revenue_estimates": lambda: self.repository.get_revenue_estimates(ticker),
                    "earnings_estimates": lambda: self.repository.get_earnings_estimates(ticker),
                    "growth_estimates": lambda: self.repository.get_growth_estimates(ticker),
                    "eps_trends": lambda: self.repository.get_eps_trends(ticker),
                    "price_targets": lambda: self.repository.get_price_targets(ticker),
                }
            )
        )


analysis_service = AnalysisService()
