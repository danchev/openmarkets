"""WSJ price history as a source for the shared history contract."""

from datetime import datetime, timezone

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation
from openmarkets.core.types import Interval, Period
from openmarkets.providers.wsj.client import decode_wsj_bars, decode_wsj_series, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.schemas.history import PriceBar, PriceHistory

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
