"""Repository layer for holdings data operations.

Provides abstractions and implementations for fetching institutional holdings,
mutual fund holdings, insider data, and major holders information.
"""

import yfinance as yf
from yfinance.config import YfConfig

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.core.provider import ProviderAdapter, dataframe_records, decode_model
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.schemas.holdings import (
    InsiderPurchase,
    InsiderRosterHolder,
    StockInstitutionalHoldings,
    StockMajorHolders,
    StockMutualFundHoldings,
)


class YFinanceHoldingsRepository(ProviderAdapter):
    """Repository for accessing holdings data from yfinance."""

    @yahoo_operation
    def get_major_holders(self, ticker: str) -> list[StockMajorHolders]:
        """Retrieve major holders information for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of major holders data.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_major_holders(), f"major holders for {ticker}", transpose=True)
        return [decode_model(StockMajorHolders, row, "holdings StockMajorHolders") for row in records]

    @yahoo_operation
    def get_institutional_holdings(self, ticker: str) -> list[StockInstitutionalHoldings]:
        """Retrieve institutional holdings for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of institutional holdings.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_institutional_holders(), f"institutional holders for {ticker}")
        return [decode_model(StockInstitutionalHoldings, row, "holdings StockInstitutionalHoldings") for row in records]

    @yahoo_operation
    def get_mutual_fund_holdings(self, ticker: str) -> list[StockMutualFundHoldings]:
        """Retrieve mutual funds that own shares of the given ticker."""
        ticker_obj = yf.Ticker(ticker, session=self.session)
        # yfinance otherwise converts HTTP failures into empty frames. Scope
        # the setting to this fetch while yahoo_operation holds the Yahoo lock.
        debug = YfConfig.debug
        hide_exceptions = debug.hide_exceptions
        debug.hide_exceptions = False
        try:
            holders = ticker_obj.get_mutualfund_holders()
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderContractError(f"Malformed Yahoo holders response for {ticker}.") from exc
        finally:
            debug.hide_exceptions = hide_exceptions
        records = dataframe_records(holders, f"mutual-fund holders for {ticker}")
        return [decode_model(StockMutualFundHoldings, row, "holdings StockMutualFundHoldings") for row in records]

    @yahoo_operation
    def get_insider_purchases(self, ticker: str) -> list[InsiderPurchase]:
        """Retrieve insider purchase transactions for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of insider purchases.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_insider_purchases(), f"insider purchases for {ticker}")
        return [decode_model(InsiderPurchase, row, "holdings InsiderPurchase") for row in records]

    @yahoo_operation
    def get_insider_roster_holders(self, ticker: str) -> list[InsiderRosterHolder]:
        """Retrieve insider roster holders for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of insider roster holders.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_insider_roster_holders(), f"insider roster for {ticker}")
        return [decode_model(InsiderRosterHolder, row, "holdings InsiderRosterHolder") for row in records]
