"""Repository layer for cryptocurrency data operations.

Fetches cryptocurrency information, historical data and sentiment
indicators from yfinance.
"""

import math

import yfinance as yf
from curl_cffi.requests import Session

from openmarkets.core.constants import DEFAULT_SENTIMENT_TICKERS, TOP_CRYPTO_TICKERS
from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, decode_model
from openmarkets.core.types import Interval, Period
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository, yahoo_history_records
from openmarkets.schemas.crypto import CryptoFastInfo, CryptoHistory, CryptoSentiment, CryptoSentimentEntry


class YFinanceCryptoRepository(ProviderAdapter):
    """Repository for fetching crypto data from yfinance."""

    @yahoo_operation
    def get_crypto_info(self, ticker: str) -> CryptoFastInfo:
        """Retrieve fast info for a cryptocurrency.

        Args:
            ticker: Cryptocurrency symbol (e.g., 'BTC', 'ETH').

        Returns:
            Fast info data for the cryptocurrency.
        """
        session = self.session
        normalized_ticker = self._normalize_ticker(ticker)
        ticker_obj = yf.Ticker(normalized_ticker, session=session)
        fast_info = ticker_obj.fast_info
        if not fast_info:
            raise DataUnavailableError(f"No cryptocurrency data available for symbol '{ticker}'.")
        return decode_model(CryptoFastInfo, fast_info, "crypto CryptoFastInfo")

    @yahoo_operation
    def get_crypto_history(self, ticker: str, period: Period = "1y", interval: Interval = "1d") -> list[CryptoHistory]:
        """Retrieve historical price data for a cryptocurrency.

        Args:
            ticker: Cryptocurrency symbol.
            period: Time period (1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, ytd, max).
            interval: Data interval (1m, 2m, 5m, 15m, 30m, 60m, 90m, 1h, 1d, 5d, 1wk, 1mo, 3mo).

        Returns:
            List of historical data points.

        Raises:
            ValueError: If period or interval is invalid.
        """
        normalized_ticker = self._normalize_ticker(ticker)
        frame = YahooHistoryRepository(session=self._session, runtime=self._runtime).get_frame(
            normalized_ticker, period, interval, adjusted=True, preserve_gaps=False
        )
        return [decode_model(CryptoHistory, row, "crypto CryptoHistory") for row in yahoo_history_records(frame)]

    @yahoo_operation
    def get_top_cryptocurrencies(self, count: int = 10) -> list[CryptoFastInfo]:
        """Retrieve quotes for a configured major-cryptocurrency watchlist.

        Args:
            count: Number of cryptocurrencies to retrieve (max 20).

        Returns:
            List of configured major cryptocurrencies.
        """
        if not 1 <= count <= 20:
            raise ValueError("count must be between 1 and 20")
        selected_cryptos = TOP_CRYPTO_TICKERS[:count]
        return [self.get_crypto_info(crypto) for crypto in selected_cryptos]

    @yahoo_operation
    def get_crypto_fear_greed_proxy(self, tickers: list[str] | None = None) -> CryptoSentiment:
        """Calculate a sentiment proxy based on cryptocurrency price movements.

        Args:
            tickers: List of cryptocurrency symbols. Uses defaults if None.

        Returns:
            Sentiment analysis and supporting per-asset data.

        Raises:
            APIError: If sentiment data could not be retrieved from upstream.
        """
        session = self.session
        if tickers is None:
            tickers = DEFAULT_SENTIMENT_TICKERS
        elif not tickers:
            raise ValueError("tickers must contain at least one symbol")
        sentiment_data = self._collect_crypto_sentiment_data(tickers, session)

        average_change = self._calculate_average_weekly_change(sentiment_data)
        sentiment_label = self._determine_sentiment_label(average_change)
        return self._build_sentiment_response(sentiment_label, average_change, sentiment_data)

    def _normalize_ticker(self, ticker: str) -> str:
        """Normalize cryptocurrency ticker to include -USD suffix.

        Args:
            ticker: Cryptocurrency symbol.

        Returns:
            Normalized ticker with -USD suffix.
        """
        normalized = ticker.strip().upper()
        if not normalized:
            raise ValueError("ticker must not be empty")
        if normalized.endswith("-USD"):
            return normalized
        return f"{normalized}-USD"

    def _collect_crypto_sentiment_data(self, tickers: list[str], session: "Session | None") -> list[dict]:
        """Collect sentiment data for given cryptocurrency tickers.

        Args:
            tickers: List of cryptocurrency symbols.
            session: Optional HTTP session for request handling.

        Returns:
            List of dictionaries containing sentiment data per crypto.
        """
        sentiment_data = []
        for crypto in tickers:
            crypto_data = self._fetch_crypto_sentiment(crypto, session)
            if crypto_data:
                sentiment_data.append(crypto_data)
        if not sentiment_data:
            raise DataUnavailableError("No cryptocurrency history was sufficient to calculate sentiment.")
        return sentiment_data

    def _fetch_crypto_sentiment(self, crypto: str, session: "Session | None") -> dict | None:
        """Fetch sentiment data for a single cryptocurrency.

        Args:
            crypto: Cryptocurrency symbol.
            session: Optional HTTP session for request handling.

        Returns:
            Dictionary with sentiment data or None if insufficient history.
        """
        history = YahooHistoryRepository(session=session, runtime=self._runtime).get_frame(
            self._normalize_ticker(crypto), "7d", adjusted=True, preserve_gaps=False
        )
        if len(history) < 2:
            return None
        weekly_change = self._calculate_weekly_change(history)
        daily_change = self._calculate_daily_change(history)
        return {
            "symbol": crypto,
            "daily_change_percent": daily_change,
            "weekly_change_percent": weekly_change,
        }

    def _percentage_change(self, current: float, baseline: float) -> float | None:
        """Calculate percentage change against a baseline price.

        Args:
            current: Current price.
            baseline: Earlier price to compare against.

        Returns:
            Percentage change, or None when the baseline is zero or either
            value is not finite. A zero or NaN baseline is a data-quality
            problem (delisted or erroneous feed), not a 100% move.
        """
        if not math.isfinite(current) or not math.isfinite(baseline) or baseline == 0:
            return None
        return ((current - baseline) / baseline) * 100

    def _calculate_weekly_change(self, history) -> float | None:
        """Calculate weekly percentage change from history data.

        Args:
            history: Historical price data DataFrame.

        Returns:
            Weekly percentage change, or None if it cannot be computed.
        """
        return self._percentage_change(float(history.iloc[-1]["Close"]), float(history.iloc[0]["Close"]))

    def _calculate_daily_change(self, history) -> float | None:
        """Calculate daily percentage change from history data.

        Args:
            history: Historical price data DataFrame.

        Returns:
            Daily percentage change, or None if it cannot be computed.
        """
        return self._percentage_change(float(history.iloc[-1]["Close"]), float(history.iloc[-2]["Close"]))

    def _calculate_average_weekly_change(self, sentiment_data: list[dict]) -> float | None:
        """Calculate average weekly change from sentiment data.

        Entries whose weekly change could not be computed are excluded
        rather than poisoning the average with NaN.

        Args:
            sentiment_data: List of sentiment data dictionaries.

        Returns:
            Average weekly percentage change, or None if no entry has a
            usable value.
        """
        changes = [
            data["weekly_change_percent"]
            for data in sentiment_data
            if data.get("weekly_change_percent") is not None and math.isfinite(data["weekly_change_percent"])
        ]
        if not changes:
            return None
        return sum(changes) / len(changes)

    def _determine_sentiment_label(self, average_change: float | None) -> str:
        """Determine sentiment label based on average weekly change.

        Args:
            average_change: Average weekly percentage change, or None when
                no usable data was available.

        Returns:
            Sentiment label string.
        """
        if average_change is None or not math.isfinite(average_change):
            return "Unknown"
        if average_change > 10:
            return "Extreme Greed"
        if average_change > 5:
            return "Greed"
        if average_change > 0:
            return "Neutral-Positive"
        if average_change > -5:
            return "Neutral-Negative"
        if average_change > -10:
            return "Fear"
        return "Extreme Fear"

    def _build_sentiment_response(
        self, sentiment_label: str, average_change: float | None, sentiment_data: list[dict]
    ) -> CryptoSentiment:
        """Build the final sentiment response dictionary.

        Args:
            sentiment_label: Determined sentiment label.
            average_change: Average weekly percentage change, or None when
                no usable data was available.
            sentiment_data: List of sentiment data dictionaries.

        Returns:
            Complete sentiment response.
        """
        return CryptoSentiment(
            sentiment_proxy=sentiment_label,
            average_weekly_change=average_change,
            crypto_data=[CryptoSentimentEntry(**entry) for entry in sentiment_data],
            note=("This is a simplified sentiment proxy based on price movements, not the official Fear & Greed Index"),
        )
