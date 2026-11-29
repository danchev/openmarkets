"""Service layer for financial statements and data operations.

Provides business logic for retrieving balance sheets, income statements,
cash flow statements, financial calendars, SEC filings, and EPS history.
Acts as an intermediary between the MCP tools layer and repository layer.
"""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Ticker
from openmarkets.repositories.financials import YFinanceFinancialsRepository
from openmarkets.schemas.financials import (
    BalanceSheetEntry,
    CuratedFinancialSummary,
    EPSHistoryEntry,
    FinancialCalendar,
    FullFinancials,
    IncomeStatementEntry,
    SecFilingRecord,
    TTMCashFlowStatementEntry,
    TTMIncomeStatementEntry,
)
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class FinancialsService(ServiceAdapter):
    """
    Service layer for financials business logic.
    Provides methods to retrieve various financial statements, calendars, filings, and EPS history for a given ticker.
    """

    def __init__(
        self,
        repository: YFinanceFinancialsRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the FinancialsService.

        Args:
            repository: Repository instance for data access. Defaults to YFinanceFinancialsRepository.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceFinancialsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> YFinanceFinancialsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    @service_cached(ttl=300.0)
    def get_curated_financials(self, ticker: Ticker) -> CuratedFinancialSummary:
        """
        Retrieve curated essential financial performance and solvency snapshot (15 metrics).

        Optimized for LLM reasoning to avoid context window bloat.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            CuratedFinancialSummary: Core financial metrics for fundamental analysis.
        """
        return self.repository.get_curated_financials(ticker)

    @tool
    def get_balance_sheet(self, ticker: Ticker) -> list[BalanceSheetEntry]:
        """
        Retrieve the balance sheet for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[BalanceSheetEntry]: List of balance sheet entries.
        """
        return self.repository.get_balance_sheet(ticker)

    @tool
    def get_income_statement(self, ticker: Ticker) -> list[IncomeStatementEntry]:
        """
        Retrieve the income statement for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[IncomeStatementEntry]: List of income statement entries.
        """
        return self.repository.get_income_statement(ticker)

    @tool
    def get_ttm_income_statement(self, ticker: Ticker) -> list[TTMIncomeStatementEntry]:
        """
        Retrieve the trailing twelve months (TTM) income statement for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[TTMIncomeStatementEntry]: List of TTM income statement entries.
        """
        return self.repository.get_ttm_income_statement(ticker)

    @tool
    def get_ttm_cash_flow_statement(self, ticker: Ticker) -> list[TTMCashFlowStatementEntry]:
        """
        Retrieve the trailing twelve months (TTM) cash flow statement for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[TTMCashFlowStatementEntry]: List of TTM cash flow statement entries.
        """
        return self.repository.get_ttm_cash_flow_statement(ticker)

    @tool
    def get_financial_calendar(self, ticker: Ticker) -> FinancialCalendar:
        """
        Retrieve the financial calendar for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            FinancialCalendar: Financial calendar data.
        """
        return self.repository.get_financial_calendar(ticker)

    @tool
    def get_sec_filings(self, ticker: Ticker) -> list[SecFilingRecord]:
        """
        Retrieve SEC filings for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[SecFilingRecord]: List of SEC filing records.
        """
        return self.repository.get_sec_filings(ticker)

    @tool
    def get_eps_history(self, ticker: Ticker) -> list[EPSHistoryEntry]:
        """
        Retrieve EPS (Earnings Per Share) history for a given ticker.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            list[EPSHistoryEntry]: List of EPS history entries.
        """
        return self.repository.get_eps_history(ticker)

    @tool
    def get_full_financials(self, ticker: Ticker) -> FullFinancials:
        """
        Retrieve a full set of financial data for a given ticker, aggregating all available financial statements and records.

        Args:
            ticker (str): The symbol of the security.

        Returns:
            FullFinancials: All financial data for the ticker.
        """
        return FullFinancials(
            **self.gather(
                {
                    "balance_sheet": lambda: self.repository.get_balance_sheet(ticker),
                    "income_statement": lambda: self.repository.get_income_statement(ticker),
                    "ttm_income_statement": lambda: self.repository.get_ttm_income_statement(ticker),
                    "ttm_cash_flow_statement": lambda: self.repository.get_ttm_cash_flow_statement(ticker),
                    "financial_calendar": lambda: self.repository.get_financial_calendar(ticker),
                    "sec_filings": lambda: self.repository.get_sec_filings(ticker),
                    "eps_history": lambda: self.repository.get_eps_history(ticker),
                }
            )
        )


financials_service = FinancialsService()
