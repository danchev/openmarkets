"""Yahoo price history as a source for the shared history contract."""

import math
import re
from datetime import timezone
from typing import TYPE_CHECKING, Any

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.provider import ProviderAdapter, decode_model, require_dataframe
from openmarkets.core.types import INTERVALS, PERIODS, Interval, Period
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.schemas.history import SPLIT_DIVIDEND_ADJUSTED, PriceBar, PriceHistory

if TYPE_CHECKING:
    import pandas as pd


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
            adjustment=f"yahoo_{SPLIT_DIVIDEND_ADJUSTED}" if adjusted else "yahoo_split_adjusted",
            period=period,
            interval=interval,
            extended_hours=extended_hours,
            data_points=points,
        )
