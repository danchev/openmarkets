"""Repository layer for stock data operations.

Fetches stock information, historical prices, dividends, splits, and other
stock-level data from yfinance.
"""

from typing import Any, Protocol

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_model, require_dataframe
from openmarkets.core.types import Interval, Period, ValuationFrequency
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository, yahoo_history_records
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
    StockHistory,
    StockInfo,
    StockSplit,
    ValuationMeasuresEntry,
)


def _event_records(value: Any, column: str) -> list[dict[str, Any]]:
    """Normalize Yahoo event histories across Series and DataFrame releases.

    Event dates belong to the index; preserve them and each observation rather
    than using dict conversion, which loses repeated dates and frame structure.
    """
    import pandas as pd

    if value is None:
        return []
    if isinstance(value, pd.Series):
        value = value.to_frame(name=column)
    frame = require_dataframe(value, f"Yahoo {column}", columns=(column,))
    if frame.empty:
        return []
    return [{"Date": instant, column: amount} for instant, amount in frame[column].items()]


class StockRepository(Protocol):
    """Stock data operations consumed by StockService.

    Implementations and test doubles satisfy this contract structurally;
    inheritance from a shared repository base is not required.
    StockService acquires price history through its separate history reader.
    """

    def get_fast_info(self, ticker: str) -> StockFastInfo: ...

    def get_info(self, ticker: str) -> StockInfo: ...

    def get_curated_info(self, ticker: str) -> CuratedStockInfo: ...

    def get_dividends(self, ticker: str) -> list[StockDividends]: ...

    def get_financial_summary(self, ticker: str) -> FinancialSummary: ...

    def get_risk_metrics(self, ticker: str) -> RiskMetrics: ...

    def get_dividend_summary(self, ticker: str) -> DividendSummary: ...

    def get_price_target(self, ticker: str) -> PriceTarget: ...

    def get_extended_financial_summary(self, ticker: str) -> ExtendedFinancialSummary: ...

    def get_quick_technical_indicators(self, ticker: str) -> QuickTechnicalIndicators: ...

    def get_splits(self, ticker: str) -> list[StockSplit]: ...

    def get_corporate_actions(self, ticker: str) -> list[CorporateActions]: ...

    def get_news(self, ticker: str) -> list[NewsItem]: ...

    def get_valuation_history(
        self,
        ticker: str,
        freq: ValuationFrequency = "quarterly",
        periods: int | None = 5,
    ) -> list[ValuationMeasuresEntry]: ...


class YFinanceStockRepository(ProviderAdapter):
    """Repository for accessing stock data from yfinance."""

    @yahoo_operation
    def get_fast_info(self, ticker: str) -> StockFastInfo:
        """Retrieve fast info for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Fast info data for the stock.

        Raises:
            DataUnavailableError: If the provider supplies no data.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        fast_info = ticker_obj.fast_info
        if not fast_info:
            raise DataUnavailableError(f"No stock data available for symbol '{ticker}'.")
        return decode_model(StockFastInfo, fast_info, f"fast info for {ticker}")

    @yahoo_operation
    def get_info(self, ticker: str) -> StockInfo:
        """Retrieve detailed info for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Detailed stock information.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        info = ticker_obj.info
        if not info:
            raise DataUnavailableError(f"No stock data available for symbol '{ticker}'.")
        return provider_model(StockInfo, info, f"stock info for {ticker}")

    @yahoo_operation
    def get_curated_info(self, ticker: str) -> CuratedStockInfo:
        """Retrieve curated stock overview (33 key fundamental metrics).

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Curated stock information.

        Raises:
            DataUnavailableError: If the provider supplies no data.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        info = ticker_obj.info
        if not info:
            raise DataUnavailableError(f"No stock data available for symbol '{ticker}'.")
        return provider_model(CuratedStockInfo, info, f"curated stock info for {ticker}")

    @yahoo_operation
    def get_history(self, ticker: str, period: Period = "1y", interval: Interval = "1d") -> list[StockHistory]:
        """Retrieve historical price data for a stock ticker.

        Args:
            ticker: Stock ticker symbol.
            period: Time period (1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, ytd, max).
            interval: Data interval (1m, 2m, 5m, 15m, 30m, 60m, 90m, 1h, 1d, 5d, 1wk, 1mo, 3mo).

        Returns:
            List of historical data points.

        Raises:
            ValueError: If period or interval is invalid.
        """
        frame = YahooHistoryRepository(session=self._session, runtime=self._runtime).get_frame(
            ticker, period, interval, adjusted=True, preserve_gaps=False
        )
        if frame.empty:
            raise DataUnavailableError(f"No price history found for symbol '{ticker}'.")
        return [decode_model(StockHistory, row, "stock StockHistory") for row in yahoo_history_records(frame)]

    @yahoo_operation
    def get_dividends(self, ticker: str) -> list[StockDividends]:
        """Retrieve dividend history for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of dividend records.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        return [
            decode_model(StockDividends, row, "stock StockDividends")
            for row in _event_records(ticker_obj.dividends, "Dividends")
        ]

    @yahoo_operation
    def get_financial_summary(self, ticker: str) -> FinancialSummary:
        """Retrieve financial summary metrics for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dictionary containing financial summary metrics.
        """
        import yfinance as yf

        session = self.session
        include_fields: set[str] = {
            "total_revenue",
            "revenue_growth",
            "gross_profits",
            "gross_margins",
            "operating_margins",
            "profit_margins",
            "operating_cashflow",
            "free_cashflow",
            "total_cash",
            "total_debt",
            "total_cash_per_share",
            "earnings_growth",
            "current_ratio",
            "quick_ratio",
            "return_on_assets",
            "return_on_equity",
            "debt_to_equity",
        }
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.info
        stock_info = provider_model(StockInfo, data, f"stock info for {ticker}")
        return FinancialSummary.model_validate(stock_info.model_dump(include=include_fields, by_alias=True))

    @yahoo_operation
    def get_risk_metrics(self, ticker: str) -> RiskMetrics:
        """Retrieve risk metrics for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dictionary containing risk metrics.
        """
        import yfinance as yf

        session = self.session
        include_fields: set[str] = {
            "audit_risk",
            "board_risk",
            "compensation_risk",
            "financial_risk",
            "governance_risk",
            "overall_risk",
            "share_holder_rights_risk",
        }
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.info
        stock_info = provider_model(StockInfo, data, f"stock info for {ticker}")
        return RiskMetrics.model_validate(stock_info.model_dump(include=include_fields, by_alias=True))

    @yahoo_operation
    def get_dividend_summary(self, ticker: str) -> DividendSummary:
        """Retrieve dividend summary for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dictionary containing dividend metrics.
        """
        import yfinance as yf

        session = self.session
        include_fields: set[str] = {
            "dividend_rate",
            "dividend_yield",
            "payout_ratio",
            "five_year_avg_dividend_yield",
            "trailing_annual_dividend_rate",
            "trailing_annual_dividend_yield",
            "ex_dividend_date",
            "last_dividend_date",
            "last_dividend_value",
        }
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.info
        stock_info = provider_model(StockInfo, data, f"stock info for {ticker}")
        return DividendSummary.model_validate(stock_info.model_dump(include=include_fields, by_alias=True))

    @yahoo_operation
    def get_price_target(self, ticker: str) -> PriceTarget:
        """Retrieve analyst price targets for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dictionary containing price target data.
        """
        import yfinance as yf

        session = self.session
        include_fields: set[str] = {
            "target_high_price",
            "target_low_price",
            "target_mean_price",
            "target_median_price",
            "recommendation_mean",
            "recommendation_key",
            "number_of_analyst_opinions",
        }
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.info
        stock_info = provider_model(StockInfo, data, f"stock info for {ticker}")
        return PriceTarget.model_validate(stock_info.model_dump(include=include_fields, by_alias=True))

    @yahoo_operation
    def get_extended_financial_summary(self, ticker: str) -> ExtendedFinancialSummary:
        """Retrieve financial summary metrics plus valuation and share counts.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dictionary containing extended financial metrics.
        """
        import yfinance as yf

        session = self.session
        include_fields: set[str] = {
            "market_cap",
            "enterprise_value",
            "float_shares",
            "shares_outstanding",
            "shares_short",
            "book_value",
            "price_to_book",
            "total_revenue",
            "revenue_growth",
            "gross_profits",
            "gross_margins",
            "operating_margins",
            "profit_margins",
            "operating_cashflow",
            "free_cashflow",
            "total_cash",
            "total_debt",
            "total_cash_per_share",
            "earnings_growth",
            "current_ratio",
            "quick_ratio",
            "return_on_assets",
            "return_on_equity",
            "debt_to_equity",
        }
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.info
        stock_info = provider_model(StockInfo, data, f"stock info for {ticker}")
        return ExtendedFinancialSummary.model_validate(stock_info.model_dump(include=include_fields, by_alias=True))

    @yahoo_operation
    def get_quick_technical_indicators(self, ticker: str) -> QuickTechnicalIndicators:
        """Retrieve quick technical indicators for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dictionary containing technical indicators.
        """
        import yfinance as yf

        session = self.session
        include_fields: set[str] = {
            "current_price",
            "fifty_day_average",
            "two_hundred_day_average",
            "fifty_day_average_change",
            "fifty_day_average_change_percent",
            "two_hundred_day_average_change",
            "two_hundred_day_average_change_percent",
            "fifty_two_week_low",
            "fifty_two_week_high",
        }
        ticker_obj = yf.Ticker(ticker, session=session)
        data = ticker_obj.info
        stock_info = provider_model(StockInfo, data, f"stock info for {ticker}")
        return QuickTechnicalIndicators.model_validate(stock_info.model_dump(include=include_fields, by_alias=True))

    @yahoo_operation
    def get_splits(self, ticker: str) -> list[StockSplit]:
        """Retrieve stock split history for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of stock split records.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        return [
            decode_model(
                StockSplit,
                {"date": row["Date"], "stock_splits": row["Stock Splits"]},
                "stock StockSplit",
            )
            for row in _event_records(ticker_obj.splits, "Stock Splits")
        ]

    @yahoo_operation
    def get_corporate_actions(self, ticker: str) -> list[CorporateActions]:
        """Retrieve corporate actions for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of corporate action records.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        actions = getattr(ticker_obj, "actions", None)
        if actions is None or (hasattr(actions, "empty") and actions.empty):
            return []
        reset_actions = actions.reset_index()
        return [
            decode_model(CorporateActions, row, "stock CorporateActions")
            for row in reset_actions.to_dict(orient="records")
        ]

    @yahoo_operation
    def get_news(self, ticker: str) -> list[NewsItem]:
        """Retrieve news items for a stock ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of news items.
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        news = ticker_obj.news
        return [decode_model(NewsItem, item, "stock NewsItem") for item in news]

    @yahoo_operation
    def get_valuation_history(
        self,
        ticker: str,
        freq: ValuationFrequency = "quarterly",
        periods: int | None = 5,
    ) -> list[ValuationMeasuresEntry]:
        """Retrieve historical valuation ratios for a stock ticker.

        Args:
            ticker: Stock ticker symbol.
            freq: Period-column grouping: "quarterly", "monthly", "yearly"
                or "trailing".
            periods: Number of period columns to return, newest first.
                None returns all available history; 0 returns only the
                "Current" column.

        Returns:
            One entry per period (newest first), each with the 9 valuation
            ratios for that period. Empty for instruments valuation
            measures do not apply to (e.g. cryptocurrencies).
        """
        import yfinance as yf

        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        measures = ticker_obj.get_valuation_measures(freq=freq, periods=periods)
        if measures.empty:
            return []
        records = measures.T.reset_index().rename(columns={"index": "period"}).to_dict("records")
        return [decode_model(ValuationMeasuresEntry, record, "stock ValuationMeasuresEntry") for record in records]
