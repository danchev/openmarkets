"""Service layer for options data operations.

Provides business logic for retrieving option chains, expiration dates,
call/put options, volume analysis, moneyness filtering, and options skew.
Acts as an intermediary between the MCP tools layer and repository layer.
"""

from datetime import date
from typing import Annotated

from curl_cffi import Session
from pydantic import Field

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Ticker
from openmarkets.providers.yahoo.repositories.options import OptionsRepository, YFinanceOptionsRepository
from openmarkets.schemas.options import (
    CallOption,
    OptionContractChain,
    OptionExpirationDate,
    OptionsByMoneyness,
    OptionsSkew,
    OptionsVolumeAnalysis,
    PutOption,
)
from openmarkets.services.adapter import ServiceAdapter
from openmarkets.services.utils import tool


class OptionsService(ServiceAdapter):
    """
    Service layer for options-related business logic.
    Provides methods to retrieve option expiration dates, option chains, call/put options, volume analysis, and advanced analytics for a given ticker.
    """

    def __init__(
        self,
        repository: OptionsRepository | None = None,
        session: "Session | None" = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the OptionsService.

        Args:
            repository: Repository instance for data access. Defaults to YFinanceOptionsRepository.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceOptionsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> OptionsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    def get_option_expiration_dates(self, ticker: Ticker) -> list[OptionExpirationDate]:
        """
        Retrieve available option expiration dates for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[OptionExpirationDate]: List of available expiration dates.
        """
        return self.repository.get_option_expiration_dates(ticker)

    @tool
    def get_option_chain(self, ticker: Ticker, expiration: date | None = None) -> OptionContractChain:
        """
        Retrieve the option contract chain for a given ticker and expiration date.

        Each contract includes a status for its displayed bid and ask. The provider does not supply a quote timestamp.

        Args:
            ticker (str): The symbol of the security.
            expiration (date | None, optional): The expiration date. If None, uses the nearest expiration.

        Returns:
            OptionContractChain: The option contract chain data.
        """
        return self.repository.get_option_chain(ticker, expiration)

    @tool
    def get_call_options(self, ticker: Ticker, expiration: date | None = None) -> list[CallOption] | None:
        """
        Retrieve call options for a given ticker and expiration date.

        Args:
            ticker (str): The symbol of the security.
            expiration (date | None, optional): The expiration date. If None, uses the nearest expiration.

        Returns:
            list[CallOption] | None: List of call options or None if unavailable.
        """
        return self.repository.get_call_options(ticker, expiration)

    @tool
    def get_put_options(self, ticker: Ticker, expiration: date | None = None) -> list[PutOption] | None:
        """
        Retrieve put options for a given ticker and expiration date.

        Args:
            ticker (str): The symbol of the security.
            expiration (date | None, optional): The expiration date. If None, uses the nearest expiration.

        Returns:
            list[PutOption] | None: List of put options or None if unavailable.
        """
        return self.repository.get_put_options(ticker, expiration)

    @tool
    def get_options_volume_analysis(self, ticker: Ticker, expiration_date: str | None = None) -> OptionsVolumeAnalysis:
        """
        Retrieve reported option volume and open interest for a ticker and expiration.

        Volume coverage counts reported contracts on each side. Sums and the volume ratio can reflect partial data.

        Args:
            ticker (str): The symbol of the security.
            expiration_date (str | None, optional): The expiration date as a string. If None, uses the nearest expiration.

        Returns:
            dict: Volume analysis data.
        """
        return self.repository.get_options_volume_analysis(ticker, expiration_date)

    @tool
    def get_options_by_moneyness(
        self,
        ticker: Ticker,
        expiration_date: str | None = None,
        moneyness_range: Annotated[float, Field(ge=0, le=1)] = 0.1,
    ) -> OptionsByMoneyness:
        """
        Retrieve options filtered by moneyness for a given ticker and expiration date.

        Args:
            ticker (str): The symbol of the security.
            expiration_date (str | None, optional): The expiration date as a string. If None, uses the nearest expiration.
            moneyness_range (float, optional): The moneyness range for filtering. Defaults to 0.1.

        Returns:
            dict: Options data filtered by moneyness.
        """
        return self.repository.get_options_by_moneyness(ticker, expiration_date, moneyness_range)

    @tool
    def get_options_skew(self, ticker: Ticker, expiration_date: str | None = None) -> OptionsSkew:
        """
        Retrieve provider-supplied implied volatility by strike, with displayed quote and trading context.

        Points retain crossed and one-sided quotes with a quote status. The last trade timestamp describes the trade.
        The provider does not supply a quote timestamp.

        Args:
            ticker (str): The symbol of the security.
            expiration_date (str | None, optional): The expiration date as a string. If None, uses the nearest expiration.

        Returns:
            dict: Options skew analysis data.
        """
        return self.repository.get_options_skew(ticker, expiration_date)
