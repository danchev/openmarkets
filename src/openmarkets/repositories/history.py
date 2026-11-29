"""One history contract over explicit Yahoo and WSJ source adapters."""

import math
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Protocol

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.provider import (
    ProviderAdapter,
    decode_model,
    provider_operation,
    require_dataframe,
    yahoo_operation,
)
from openmarkets.core.types import INTERVALS, PERIODS, Interval, Period
from openmarkets.core.wsj import decode_wsj_bars, decode_wsj_series, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.schemas.history import PriceBar, PriceHistory, PriceSource

if TYPE_CHECKING:
    import pandas as pd

# These are supported requests, not claims of equal upstream retention/coverage.
WSJ_PERIODS = {
    "1d": "D1",
    "5d": "D5",
    "1mo": "P1M",
    "3mo": "P3M",
    "6mo": "P6M",
    "1y": "P1Y",
    "2y": "P2Y",
    "5y": "P5Y",
    "10y": "P10Y",
    "max": "all",
}
WSJ_INTERVALS = {
    "1m": "PT1M",
    "2m": "PT2M",
    "5m": "PT5M",
    "15m": "PT15M",
    "30m": "PT30M",
    "60m": "PT1H",
    "1h": "PT1H",
    "1d": "P1D",
    "1wk": "P1W",
    "1mo": "P1M",
}


def yahoo_history_records(frame: "pd.DataFrame") -> list[dict[str, Any]]:
    """Normalize Yahoo daily/intraday date labels without altering observations."""
    if frame.empty:
        return []
    frame = frame.reset_index()
    date_field = next((key for key in ("Datetime", "Date", "index") if key in frame.columns), None)
    if date_field is None:
        raise ProviderContractError("Yahoo price history has no observation dates")
    return frame.rename(columns={date_field: "Date"}).to_dict(orient="records")


class YahooHistoryRepository(ProviderAdapter):
    @yahoo_operation
    def get_frame(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
        *,
        extended_hours: bool = False,
        adjusted: bool = False,
        preserve_gaps: bool = True,
    ) -> "pd.DataFrame":
        """Fetch a frame with explicit adjustment, gap, and error policy.

        Internal callers may request positive durations such as seven calendar
        days (7d); public tool signatures retain their fixed period choices.
        Callers own result projection and absence semantics. In particular,
        portfolio alignment remains in the quantitative core.
        """
        import yfinance as yf

        if period not in PERIODS and (
            not isinstance(period, str) or re.fullmatch(r"[1-9][0-9]*(?:d|wk|mo|y)", period) is None
        ):
            raise ValueError("Invalid period. Expected a supported Yahoo range or positive duration such as '7d'.")
        if interval not in INTERVALS:
            raise ValueError(f"Invalid interval. Must be one of: {', '.join(INTERVALS)}.")
        # Explicit per-call errors avoid changing yfinance's global debug
        # policy. The supported raise_errors flag currently emits an upstream
        # deprecation warning, but preserves isolation from other Yahoo callers.
        return require_dataframe(
            yf.Ticker(ticker, session=self.session).history(
                period=period,
                interval=interval,
                prepost=extended_hours,
                auto_adjust=adjusted,
                raise_errors=True,
                keepna=preserve_gaps,
                **({"timeout": self._runtime.timeout} if self._runtime is not None else {}),
            ),
            f"Yahoo history for {ticker}",
            columns=("Close",),
        )

    @yahoo_operation
    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        frame = self.get_frame(ticker, period, interval, extended_hours=extended_hours, adjusted=adjusted)
        if frame.empty:
            raise DataUnavailableError(f"No price history found for symbol '{ticker}'.")
        points = []
        for row in yahoo_history_records(frame):
            close = row.get("Close")
            # Missing observations are not fabricated. A bad numeric shape is
            # rejected by the model; a provider NaN represents a missing close.
            if isinstance(close, float) and math.isnan(close):
                close = None
            values = {
                field: row.get(key)
                for field, key in (
                    ("open", "Open"),
                    ("high", "High"),
                    ("low", "Low"),
                    ("volume", "Volume"),
                    ("dividends", "Dividends"),
                    ("stock_splits", "Stock Splits"),
                )
            }
            values = {
                key: None if isinstance(value, float) and math.isnan(value) else value for key, value in values.items()
            }
            point = decode_model(PriceBar, {"date": row["Date"], "close": close, **values}, "Yahoo price bar")
            date = (
                point.date.replace(tzinfo=timezone.utc)
                if point.date.tzinfo is None
                else point.date.astimezone(timezone.utc)
            )
            points.append(point.model_copy(update={"date": date}))
        if not any(point.close is not None for point in points):
            raise DataUnavailableError(f"No usable price history found for symbol '{ticker}'.")
        return PriceHistory(
            symbol=ticker.strip().upper(),
            source="yahoo",
            adjustment="yahoo_split_dividend_adjusted" if adjusted else "yahoo_split_adjusted",
            period=period,
            interval=interval,
            extended_hours=extended_hours,
            data_points=points,
        )


class WSJHistoryRepository(ProviderAdapter):
    @provider_operation
    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        if adjusted:
            raise ValueError("WSJ does not support requested split-and-dividend adjustment; use source='yahoo'")
        if period not in WSJ_PERIODS or interval not in WSJ_INTERVALS:
            raise ValueError(f"WSJ does not support period={period!r}, interval={interval!r}")
        key, _, _, _ = resolve_wsj_key(ticker)
        raw = fetch_wsj_timeseries(
            wsj_key=key,
            timeframe=WSJ_PERIODS[period],
            step=WSJ_INTERVALS[interval],
            datatypes=["Open", "High", "Low", "Last"],
            session=self.session,
            extended_hours=extended_hours,
        )
        points = [
            decode_model(PriceBar, row, "WSJ price bar") for row in decode_wsj_bars(raw, intraday=True, volume=True)
        ]
        # Preserve provider-reported gaps, without inventing calendar dates.
        ticks, _ = decode_wsj_series(raw)
        by_date = {point.date: point for point in points}
        points = [
            by_date.get(instant) or PriceBar.model_validate({"date": instant, "close": None})
            for instant in (datetime.fromtimestamp(tick / 1000, tz=timezone.utc) for tick in ticks)
        ]
        if not any(point.close is not None for point in points):
            raise DataUnavailableError(f"No usable price history found for symbol '{ticker}'.")
        return PriceHistory(
            symbol=ticker.strip().upper(),
            source="wsj",
            adjustment="wsj_native",
            period=period,
            interval=interval,
            extended_hours=extended_hours,
            data_points=points,
        )


class HistoryReader(Protocol):
    """Read chronological history with at least one usable closing price.

    The reader owns source selection, acquisition, and normalization. Omitted
    sources select a preferred enabled provider; failures never switch sources.
    """

    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory: ...


class PriceHistoryRepository(ProviderAdapter):
    """Route a request once; failures never cause a silent source substitution."""

    def get_history(
        self,
        ticker: str,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        if not ticker.strip():
            raise ValueError("Ticker must not be empty")
        enabled = self._runtime.providers if self._runtime is not None else frozenset({"yahoo", "wsj"})
        if source is None:
            source = next((candidate for candidate in ("yahoo", "wsj") if candidate in enabled), None)
        if source not in {"yahoo", "wsj"}:
            raise ValueError(f"Unsupported history source: {source}")
        if self._runtime is not None and source not in self._runtime.providers:
            raise ValueError(f"Source '{source}' is not enabled")
        adapter = YahooHistoryRepository if source == "yahoo" else WSJHistoryRepository
        result = adapter(session=self._session, runtime=self._runtime).get_history(
            ticker, period, interval, extended_hours=extended_hours, adjusted=adjusted
        )
        dates = [bar.date for bar in result.data_points]
        if dates != sorted(set(dates)):
            raise ProviderContractError("Price history observations must have unique, increasing timestamps")
        return result
