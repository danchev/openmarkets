"""Service layer for stock data operations.

Provides business logic for retrieving stock information, historical prices,
dividends, financial summaries, risk metrics, technical indicators, splits,
corporate actions, and news. Acts as an intermediary between the MCP tools
layer and repository layer.
"""

from typing import Annotated, Any

from curl_cffi.requests import Session
from pydantic import AfterValidator, Field

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Interval, Period, Ticker, ValuationFrequency
from openmarkets.repositories.history import PriceHistoryRepository
from openmarkets.repositories.stock import StockRepository, YFinanceStockRepository
from openmarkets.schemas.history import PriceHistory, PriceSource
from openmarkets.schemas.stock import (
    CorporateActions,
    CuratedStockInfo,
    DividendSummary,
    ExtendedFinancialSummary,
    FinancialSummary,
    NewsItem,
    PriceTarget,
    QuickTechnicalIndicators,
    RiskMetrics,
    StockDividends,
    StockFastInfo,
    StockInfo,
    StockSplit,
    ValuationMeasuresEntry,
)
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


def _validate_info_fields(fields: list[str]) -> list[str]:
    """Use the serialization schema as the authority for public field names."""
    public_fields = StockInfo.model_json_schema(mode="serialization", by_alias=True)["properties"]
    unknown = set(fields) - public_fields.keys()
    if unknown:
        raise ValueError(f"Unknown stock info fields: {', '.join(sorted(unknown))}")
    return fields


class StockService(ServiceAdapter):
    """
    Service layer for stock-related business logic.
    Provides methods to retrieve stock info, history, dividends, financial summaries, risk metrics, technical indicators, splits, corporate actions, and news for a given ticker.
    """

    def __init__(
        self,
        repository: StockRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
        history_repository: PriceHistoryRepository | None = None,
    ):
        """Initialize the StockService.

        Args:
            repository: Repository instance for YFinance data access. Defaults to YFinanceStockRepository.
            history_repository: Shared Yahoo/WSJ history router.
            session: HTTP session for requests. Defaults to chrome-impersonating Session.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else YFinanceStockRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )
        self._history_repository = validate_provider_resources(
            history_repository
            if history_repository is not None
            else PriceHistoryRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> StockRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @property
    def history_repository(self) -> PriceHistoryRepository:
        return self._history_repository

    @tool
    @service_cached(ttl=300.0)
    def get_fast_info(self, ticker: Ticker) -> StockFastInfo:
        """
        Retrieve fast info for a specific stock ticker.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            StockFastInfo: Fast info data for the given ticker.
        """
        return self.repository.get_fast_info(ticker)

    @tool
    @service_cached(ttl=300.0)
    def get_info(
        self, ticker: Ticker, fields: Annotated[list[str], AfterValidator(_validate_info_fields)] | None = None
    ) -> Annotated[dict[str, Any] | StockInfo, Field(union_mode="left_to_right")]:
        """
        Retrieve detailed info for a specific stock ticker.

        Select public field names such as longName or marketCap to return only
        those fields. Omit fields for full information; an empty list selects
        nothing. Unknown field names are rejected.

        Args:
            ticker (str): The symbol of the stock.
            fields (list[str], optional): Specific field names to return (e.g. ['marketCap', 'trailingPE']).
                If omitted, returns the complete StockInfo model.

        Returns:
            StockInfo | dict: Detailed info data or pruned dictionary of requested fields.
        """
        if fields is not None:
            _validate_info_fields(fields)
            if not fields:
                return {}
        info_model = self.repository.get_info(ticker)
        if fields is None:
            return info_model
        # Prefer the dictionary branch during SDK output validation so a
        # projection is not expanded back into StockInfo with unrelated nulls.
        data = info_model.model_dump(mode="json", by_alias=True)
        return {field: data[field] for field in fields}

    @tool
    @service_cached(ttl=300.0)
    def get_curated_info(self, ticker: Ticker) -> CuratedStockInfo:
        """
        Retrieve curated stock fundamental overview (33 essential metrics).

        Optimized for LLM reasoning to avoid context window bloat.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            CuratedStockInfo: Curated stock information.
        """
        return self.repository.get_curated_info(ticker)

    @tool
    @service_cached(ttl=300.0)
    def get_history(
        self,
        ticker: Ticker,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        """Retrieve daily or intraday OHLCV with explicit source and adjustment metadata.

        Prefer Yahoo when enabled. Set extended_hours for pre/post-market bars.
        adjusted requests split-and-dividend-adjusted Yahoo prices; WSJ rejects
        that option. Provider-native prices need not agree across sources.
        """
        return self.history_repository.get_history(
            ticker,
            period,
            interval,
            source=self.resolve_source("get_history", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    def get_dividends(self, ticker: Ticker) -> list[StockDividends]:
        """
        Retrieve dividend history for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            list[StockDividends]: List of dividend records.
        """
        return self.repository.get_dividends(ticker)

    @tool
    def get_financial_summary(self, ticker: Ticker) -> FinancialSummary:
        """
        Retrieve profitability, liquidity and cash-flow metrics for a stock.

        Covers revenue, margins, cash flow, debt and return ratios. Use
        get_extended_financial_summary instead when valuation or share-count
        metrics are also needed.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            FinancialSummary: Profitability, liquidity and cash-flow metrics.
        """
        return self.repository.get_financial_summary(ticker)

    @tool
    def get_risk_metrics(self, ticker: Ticker) -> RiskMetrics:
        """
        Retrieve risk metrics for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            dict: Risk metrics data.
        """
        return self.repository.get_risk_metrics(ticker)

    @tool
    def get_dividend_summary(self, ticker: Ticker) -> DividendSummary:
        """
        Retrieve a summary of dividend data for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            dict: Dividend summary data.
        """
        return self.repository.get_dividend_summary(ticker)

    @tool
    def get_price_target(self, ticker: Ticker) -> PriceTarget:
        """
        Retrieve price target data for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            dict: Price target data.
        """
        return self.repository.get_price_target(ticker)

    @tool
    def get_extended_financial_summary(self, ticker: Ticker) -> ExtendedFinancialSummary:
        """
        Retrieve the financial summary plus valuation and share-count metrics.

        A superset of get_financial_summary, adding market cap, enterprise
        value, share counts, book value and price-to-book.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            ExtendedFinancialSummary: Financial summary with valuation metrics.
        """
        return self.repository.get_extended_financial_summary(ticker)

    @tool
    def get_quick_technical_indicators(self, ticker: Ticker) -> QuickTechnicalIndicators:
        """
        Retrieve quick technical indicators for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            dict: Technical indicators data.
        """
        return self.repository.get_quick_technical_indicators(ticker)

    @tool
    def get_splits(self, ticker: Ticker) -> list[StockSplit]:
        """
        Retrieve stock split history for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            list[StockSplit]: List of stock split records.
        """
        return self.repository.get_splits(ticker)

    @tool
    def get_corporate_actions(self, ticker: Ticker) -> list[CorporateActions]:
        """
        Retrieve corporate actions for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            list[CorporateActions]: List of corporate action records.
        """
        return self.repository.get_corporate_actions(ticker)

    @tool
    def get_news(self, ticker: Ticker) -> list[NewsItem]:
        """
        Retrieve news items for a stock.

        Args:
            ticker (str): The symbol of the stock.

        Returns:
            list[NewsItem]: List of news items.
        """
        return self.repository.get_news(ticker)

    @tool
    def get_valuation_history(
        self, ticker: Ticker, freq: ValuationFrequency = "quarterly", periods: int | None = 5
    ) -> list[ValuationMeasuresEntry]:
        """
        Retrieve historical valuation ratios (P/E, P/S, P/B, EV/EBITDA, PEG, market cap,
        enterprise value) for a stock, one entry per period.

        Unlike get_financial_summary or get_extended_financial_summary, which are a
        current snapshot, this returns a short history so trend can be seen across
        recent quarters or years.

        Args:
            ticker (str): The symbol of the stock.
            freq (str, optional): Period-column grouping: 'quarterly', 'monthly',
                'yearly' or 'trailing'. Defaults to 'quarterly'.
            periods (int | None, optional): Number of period columns to return, newest
                first. None returns all available history; 0 returns only the current
                value. Defaults to 5.

        Returns:
            list[ValuationMeasuresEntry]: Valuation ratios per period, newest first.
                Empty for instruments valuation measures do not apply to (e.g.
                cryptocurrencies).
        """
        return self.repository.get_valuation_history(ticker, freq, periods)
