"""Service layer for holdings data operations.

Provides business logic for retrieving major holders, institutional holdings,
mutual fund holdings, insider transactions, and comprehensive holdings reports.
Acts as an intermediary between the MCP tools layer and repository layer.
"""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Ticker
from openmarkets.repositories.holdings import YFinanceHoldingsRepository
from openmarkets.schemas.holdings import (
    FullHoldings,
    InsiderPurchase,
    InsiderRosterHolder,
    StockInstitutionalHoldings,
    StockMajorHolders,
    StockMutualFundHoldings,
)
from openmarkets.services.adapter import ServiceAdapter
from openmarkets.services.utils import tool


class HoldingsService(ServiceAdapter):
    """
    Service layer for holdings-related business logic.
    Provides methods to retrieve major holders, institutional holdings, mutual fund holdings, insider purchases, and full holdings data for a given ticker.
    """

    def __init__(
        self,
        repository: YFinanceHoldingsRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the HoldingsService.

        Args:
            repository: Repository instance for data access. Defaults to YFinanceHoldingsRepository.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceHoldingsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceHoldingsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    def get_major_holders(self, ticker: Ticker) -> list[StockMajorHolders]:
        """
        Retrieve major holders for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Major holders data from the repository.
        """
        return self.repository.get_major_holders(ticker)

    @tool
    def get_institutional_holdings(self, ticker: Ticker) -> list[StockInstitutionalHoldings]:
        """
        Retrieve institutional holdings for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Institutional holdings data from the repository.
        """
        return self.repository.get_institutional_holdings(ticker)

    @tool
    def get_mutual_fund_holdings(self, ticker: Ticker) -> list[StockMutualFundHoldings]:
        """
        Retrieve mutual fund holdings for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            Any: Mutual fund holdings data from the repository.
        """
        return self.repository.get_mutual_fund_holdings(ticker)

    @tool
    def get_insider_purchases(self, ticker: Ticker) -> list[InsiderPurchase]:
        """
        Retrieve insider purchases for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[InsiderPurchase]: Insider purchase activity.
        """
        return self.repository.get_insider_purchases(ticker)

    @tool
    def get_insider_roster_holders(self, ticker: Ticker) -> list[InsiderRosterHolder]:
        """
        Retrieve the insider roster for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[InsiderRosterHolder]: Insiders and their holdings.
        """
        return self.repository.get_insider_roster_holders(ticker)

    @tool
    def get_full_holdings(self, ticker: Ticker) -> FullHoldings:
        """
        Retrieve a full set of holdings data for a given ticker, aggregating all available holdings information.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            FullHoldings: All holdings data for the ticker.
        """
        return FullHoldings(
            **self.gather(
                {
                    "major_holders": lambda: self.repository.get_major_holders(ticker),
                    "institutional_holdings": lambda: self.repository.get_institutional_holdings(ticker),
                    "mutual_fund_holdings": lambda: self.repository.get_mutual_fund_holdings(ticker),
                    "insider_purchases": lambda: self.repository.get_insider_purchases(ticker),
                    "insider_roster_holders": lambda: self.repository.get_insider_roster_holders(ticker),
                }
            )
        )


holdings_service = HoldingsService()
