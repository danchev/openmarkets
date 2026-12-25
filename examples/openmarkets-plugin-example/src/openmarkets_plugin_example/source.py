"""A price-history source: synthetic, deterministic, and offline."""

import math
from datetime import datetime, timedelta, timezone
from zlib import crc32

from openmarkets.plugin import ProviderAdapter, provider_operation
from openmarkets.schemas.history import PriceBar, PriceHistory

_PERIOD_DAYS = {"1d": 1, "5d": 5, "1mo": 21, "3mo": 63, "6mo": 126, "1y": 252}
_EPOCH = datetime(2024, 1, 1, tzinfo=timezone.utc)


def synthetic_closes(symbol: str, count: int) -> list[float]:
    """A repeatable wave seeded by the symbol; it has no market meaning."""
    seed = crc32(symbol.encode()) % 400 + 20
    return [round(seed * (1 + 0.05 * math.sin(index / 5)), 2) for index in range(count)]


class ExampleHistorySource(ProviderAdapter):
    """Implements the ``price_history`` port.

    ProviderAdapter supplies the ``(session=None, *, runtime=None)`` constructor
    and the ``session`` property for real HTTP providers.
    """

    @provider_operation
    def get_history(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
        *,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> PriceHistory:
        if interval != "1d" or period not in _PERIOD_DAYS:
            raise ValueError(f"The example source does not support period={period!r}, interval={interval!r}")
        if adjusted or extended_hours:
            raise ValueError("The example source supports neither adjusted nor extended-hours prices")
        symbol = ticker.strip().upper()
        closes = synthetic_closes(symbol, _PERIOD_DAYS[period])
        return PriceHistory(
            symbol=symbol,
            # Report this provider's name; the adjustment policy must start with it.
            source="example",
            adjustment="example_synthetic",
            period=period,
            interval=interval,
            extended_hours=False,
            data_points=[
                PriceBar.model_validate({"date": _EPOCH + timedelta(days=index), "close": close})
                for index, close in enumerate(closes)
            ],
        )
