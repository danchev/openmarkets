"""Service layer for fund data operations.

Provides business logic for retrieving fund information, holdings, sector weightings,
operations data, and fund overviews. Acts as an intermediary between the MCP tools
layer and repository layer.
"""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Ticker
from openmarkets.repositories.funds import YFinanceFundsRepository
from openmarkets.schemas.funds import (
    FundAssetClassHolding,
    FundBondHolding,
    FundEquityHolding,
    FundInfo,
    FundOperations,
    FundOverview,
    FundSectorWeighting,
    FundTopHolding,
)
from openmarkets.services.adapter import ServiceAdapter
from openmarkets.services.utils import tool


class FundsService(ServiceAdapter):
    """
    Service layer for fund-related business logic.
    Provides methods to retrieve fund information, holdings, sector weightings, operations, and overviews for a given ticker.
    """

    def __init__(
        self,
        repository: YFinanceFundsRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the FundsService.

        Args:
            repository: Repository instance for data access. Defaults to YFinanceFundsRepository.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceFundsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceFundsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    def get_fund_info(self, ticker: Ticker) -> FundInfo:
        """
        Retrieve general information for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            FundInfo: Information about the fund.
        """
        return self.repository.get_fund_info(ticker)

    @tool
    def get_fund_sector_weighting(self, ticker: Ticker) -> FundSectorWeighting | None:
        """
        Retrieve sector weighting data for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            FundSectorWeighting | None: Sector weighting data or None if unavailable.
        """
        return self.repository.get_fund_sector_weighting(ticker)

    @tool
    def get_fund_operations(self, ticker: Ticker) -> FundOperations | None:
        """
        Retrieve operations data for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            FundOperations | None: Operations data or None if unavailable.
        """
        return self.repository.get_fund_operations(ticker)

    @tool
    def get_fund_overview(self, ticker: Ticker) -> FundOverview | None:
        """
        Retrieve an overview for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            FundOverview | None: Overview data or None if unavailable.
        """
        return self.repository.get_fund_overview(ticker)

    @tool
    def get_fund_top_holdings(self, ticker: Ticker) -> list[FundTopHolding]:
        """
        Retrieve the top holdings for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            list[FundTopHolding]: List of top holdings in the fund.
        """
        return self.repository.get_fund_top_holdings(ticker)

    @tool
    def get_fund_bond_holdings(self, ticker: Ticker) -> list[FundBondHolding]:
        """
        Retrieve the bond holdings for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            list[FundBondHolding]: List of bond holdings in the fund.
        """
        return self.repository.get_fund_bond_holdings(ticker)

    @tool
    def get_fund_equity_holdings(self, ticker: Ticker) -> list[FundEquityHolding]:
        """
        Retrieve the equity holdings for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            list[FundEquityHolding]: List of equity holdings in the fund.
        """
        return self.repository.get_fund_equity_holdings(ticker)

    @tool
    def get_fund_asset_class_holdings(self, ticker: Ticker) -> FundAssetClassHolding | None:
        """
        Retrieve asset class holdings for a specific fund.

        Args:
            ticker (str): The symbol of the fund.

        Returns:
            FundAssetClassHolding | None: Asset class holdings data or None if unavailable.
        """
        return self.repository.get_fund_asset_class_holdings(ticker)


funds_service = FundsService()
