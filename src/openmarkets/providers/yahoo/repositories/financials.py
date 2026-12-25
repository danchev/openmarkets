"""Repository layer for financial data operations.

Provides abstractions and implementations for fetching balance sheets,
income statements, cash flow statements, and other financial data.
"""

import yfinance as yf

from openmarkets.core.provider import ProviderAdapter, dataframe_records, decode_model, require_mapping
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.schemas.financials import (
    BalanceSheetEntry,
    CuratedFinancialSummary,
    EPSHistoryEntry,
    FinancialCalendar,
    IncomeStatementEntry,
    SecFilingRecord,
    TTMCashFlowStatementEntry,
    TTMIncomeStatementEntry,
)


class YFinanceFinancialsRepository(ProviderAdapter):
    """Repository for accessing financial data from yfinance."""

    @yahoo_operation
    def get_curated_financials(self, ticker: str) -> CuratedFinancialSummary:
        """Retrieve curated financial performance and solvency snapshot.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            CuratedFinancialSummary with 15 core financial metrics.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        info = require_mapping(ticker_obj.info, f"yfinance info for {ticker}")
        return decode_model(
            CuratedFinancialSummary,
            {
                "symbol": info.get("symbol", ticker),
                "total_revenue": info.get("totalRevenue"),
                "gross_profit": info.get("grossProfits"),
                "operating_income": info.get("operatingIncome"),
                "net_income": info.get("netIncomeToCommon"),
                "ebitda": info.get("ebitda"),
                "operating_cashflow": info.get("operatingCashflow"),
                "free_cashflow": info.get("freeCashflow"),
                "total_cash": info.get("totalCash"),
                "total_debt": info.get("totalDebt"),
                "current_ratio": info.get("currentRatio"),
                "debt_to_equity": info.get("debtToEquity"),
                "gross_margin": info.get("grossMargins"),
                "operating_margin": info.get("operatingMargins"),
                "profit_margin": info.get("profitMargins"),
                "return_on_equity": info.get("returnOnEquity"),
                "return_on_assets": info.get("returnOnAssets"),
            },
            "financials CuratedFinancialSummary",
        )

    @yahoo_operation
    def get_balance_sheet(self, ticker: str) -> list[BalanceSheetEntry]:
        """Retrieve balance sheet data for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of balance sheet entries.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_balance_sheet(), f"balance sheet for {ticker}", transpose=True)
        return [decode_model(BalanceSheetEntry, row, "financials BalanceSheetEntry") for row in records]

    @yahoo_operation
    def get_income_statement(self, ticker: str) -> list[IncomeStatementEntry]:
        """Retrieve income statement data for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of income statement entries.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_income_stmt(), f"income statement for {ticker}", transpose=True)
        return [decode_model(IncomeStatementEntry, row, "financials IncomeStatementEntry") for row in records]

    @yahoo_operation
    def get_ttm_income_statement(self, ticker: str) -> list[TTMIncomeStatementEntry]:
        """Retrieve trailing twelve months income statement for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of TTM income statement entries.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.ttm_income_stmt, f"TTM income statement for {ticker}", transpose=True)
        return [decode_model(TTMIncomeStatementEntry, row, "financials TTMIncomeStatementEntry") for row in records]

    @yahoo_operation
    def get_ttm_cash_flow_statement(self, ticker: str) -> list[TTMCashFlowStatementEntry]:
        """Retrieve trailing twelve months cash flow statement for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of TTM cash flow statement entries.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.ttm_cash_flow, f"TTM cash flow statement for {ticker}", transpose=True)
        return [decode_model(TTMCashFlowStatementEntry, row, "financials TTMCashFlowStatementEntry") for row in records]

    @yahoo_operation
    def get_financial_calendar(self, ticker: str) -> FinancialCalendar:
        """Retrieve financial calendar for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Financial calendar data.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        data = require_mapping(ticker_obj.get_calendar(), f"financial calendar for {ticker}")
        return decode_model(FinancialCalendar, data, "financials FinancialCalendar")

    @yahoo_operation
    def get_sec_filings(self, ticker: str) -> list[SecFilingRecord]:
        """Retrieve SEC filings for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of SEC filing records.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.get_sec_filings()
        if data is None:
            return []
        if not isinstance(data, list):
            from openmarkets.core.exceptions import ProviderContractError

            raise ProviderContractError(f"SEC filings for {ticker} returned {type(data).__name__}; expected a list")
        return [decode_model(SecFilingRecord, filing, "financials SecFilingRecord") for filing in data]

    @yahoo_operation
    def get_eps_history(self, ticker: str) -> list[EPSHistoryEntry]:
        """Retrieve EPS history for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of EPS history entries.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        records = dataframe_records(ticker_obj.get_earnings_dates(), f"earnings dates for {ticker}")
        return [decode_model(EPSHistoryEntry, row, "financials EPSHistoryEntry") for row in records]
