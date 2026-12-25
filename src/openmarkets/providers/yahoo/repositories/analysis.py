"""Repository layer for stock analysis data operations.

Provides abstractions and implementations for fetching analyst recommendations,
earnings estimates, revenue estimates, and other analysis-related data.
"""

import yfinance as yf

from openmarkets.core.provider import ProviderAdapter, dataframe_records, decode_model, provider_model
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.schemas.analysis import (
    AnalystPriceTargets,
    AnalystRecommendation,
    AnalystRecommendationChange,
    EarningsEstimate,
    EPSTrend,
    GrowthEstimates,
    RevenueEstimate,
)


class YFinanceAnalysisRepository(ProviderAdapter):
    """YFinance implementation of the Analysis repository."""

    @yahoo_operation
    def get_analyst_recommendations(self, ticker: str) -> list[AnalystRecommendation]:
        """Retrieve analyst recommendations for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of analyst recommendations.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "recommendations_summary", None)
        records = dataframe_records(data, "analyst response")
        if records and "period" not in records[0] and isinstance(records[0].get("index"), str):
            records = [{**record, "period": record["index"]} for record in records]
        return [decode_model(AnalystRecommendation, rec, "analysis AnalystRecommendation") for rec in records]

    @yahoo_operation
    def get_recommendation_changes(self, ticker: str) -> list[AnalystRecommendationChange]:
        """Retrieve recommendation changes for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of recommendation changes.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "upgrades_downgrades", None)
        records = dataframe_records(data, "recommendation changes")
        records = [
            {
                **record,
                "Date": record.get("GradeDate", record.get("Date")),
                "To Rating": record.get("ToGrade", record.get("To Rating")),
                "From Rating": record.get("FromGrade", record.get("From Rating")),
            }
            for record in records
        ]
        return [
            decode_model(AnalystRecommendationChange, rec, "analysis AnalystRecommendationChange") for rec in records
        ]

    @yahoo_operation
    def get_revenue_estimates(self, ticker: str) -> list[RevenueEstimate]:
        """Retrieve revenue estimates for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of revenue estimates.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "revenue_estimate", None)
        records = dataframe_records(data, "analyst response")
        if records and "period" not in records[0] and isinstance(records[0].get("index"), str):
            records = [{**record, "period": record["index"]} for record in records]
        return [decode_model(RevenueEstimate, rec, "analysis RevenueEstimate") for rec in records]

    @yahoo_operation
    def get_earnings_estimates(self, ticker: str) -> list[EarningsEstimate]:
        """Retrieve earnings estimates for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of earnings estimates.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "earnings_estimate", None)
        records = dataframe_records(data, "analyst response")
        if records and "period" not in records[0] and isinstance(records[0].get("index"), str):
            records = [{**record, "period": record["index"]} for record in records]
        return [decode_model(EarningsEstimate, rec, "analysis EarningsEstimate") for rec in records]

    @yahoo_operation
    def get_growth_estimates(self, ticker: str) -> list[GrowthEstimates]:
        """Retrieve growth estimates for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of growth estimates.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "growth_estimates", None)
        records = dataframe_records(data, "analyst response")
        if records and "period" not in records[0] and isinstance(records[0].get("index"), str):
            records = [{**record, "period": record["index"]} for record in records]
        return [decode_model(GrowthEstimates, rec, "analysis GrowthEstimates") for rec in records]

    @yahoo_operation
    def get_eps_trends(self, ticker: str) -> list[EPSTrend]:
        """Retrieve EPS trends for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of EPS trends.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "eps_trend", None)
        records = dataframe_records(data, "analyst response")
        if records and "period" not in records[0] and isinstance(records[0].get("index"), str):
            records = [{**record, "period": record["index"]} for record in records]
        return [decode_model(EPSTrend, rec, "analysis EPSTrend") for rec in records]

    @yahoo_operation
    def get_price_targets(self, ticker: str) -> AnalystPriceTargets:
        """Retrieve analyst price targets for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Analyst price targets.
        """
        session = self.session
        yf_ticker = yf.Ticker(ticker, session=session)
        data = getattr(yf_ticker, "analyst_price_targets", None)
        return provider_model(AnalystPriceTargets, data, "analyst price targets")
