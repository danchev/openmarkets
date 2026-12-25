"""Technical series computed locally over the shared history contract."""

from typing import cast

from curl_cffi.requests import Session

from openmarkets.core import indicators
from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.provider import ProviderAdapter, validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import Interval, Period
from openmarkets.repositories.history import HistoryReader, PriceHistoryRepository
from openmarkets.schemas.history import PriceSource
from openmarkets.schemas.technical_analysis import (
    BollingerPoint,
    BollingerSeries,
    IndicatorPoint,
    IndicatorSeries,
    MACDPoint,
    MACDSeries,
    SupportResistanceLevelsDict,
    TechnicalIndicatorsDict,
    VolatilityMetricsDict,
)


class TechnicalIndicatorRepository(ProviderAdapter):
    """Compute technical results over an injected normalized history reader."""

    def __init__(
        self,
        session: "Session | None" = None,
        *,
        runtime: ProviderRuntime | None = None,
        history_reader: HistoryReader | None = None,
    ):
        super().__init__(session=session, runtime=runtime)
        self._history_reader = validate_provider_resources(
            history_reader if history_reader is not None else PriceHistoryRepository(session=session, runtime=runtime),
            session=session,
            runtime=runtime,
        )

    @property
    def history_reader(self) -> HistoryReader:
        return self._history_reader

    def get_line(
        self,
        ticker: str,
        indicator: str,
        window: int,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> IndicatorSeries:
        if window < (2 if indicator == "rsi" else 1):
            raise ValueError("Invalid indicator window")
        if indicator not in {"sma", "ema", "rsi"}:
            raise ValueError(f"Unknown indicator: {indicator}")
        history = self.history_reader.get_history(
            ticker, period, interval, source=source, extended_hours=extended_hours, adjusted=adjusted
        )
        calculate = {"sma": indicators.sma, "ema": indicators.ema, "rsi": indicators.rsi}[indicator]
        values = calculate([point.close for point in history.data_points], window)
        points = [
            IndicatorPoint(date=bar.date, price=bar.close, value=value)
            for bar, value in zip(history.data_points, values, strict=True)
            if value is not None and bar.close is not None
        ]
        if not points:
            raise DataUnavailableError("Insufficient observations for indicator warm-up")
        calculation = {
            "sma": "Arithmetic mean of window observed closes",
            "ema": "SMA seed then alpha=2/(window+1)",
            "rsi": "Wilder smoothing; SMA seed of window changes; flat window=50",
        }[indicator]
        return IndicatorSeries(
            **history.model_dump(exclude={"data_points"}),
            indicator=indicator.upper(),
            window=window,
            calculation=calculation,
            data_points=points,
        )

    def get_macd(
        self,
        ticker: str,
        fast_window: int = 12,
        slow_window: int = 26,
        signal_window: int = 9,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> MACDSeries:
        indicators.macd([], fast_window, slow_window, signal_window)
        history = self.history_reader.get_history(
            ticker, period, interval, source=source, extended_hours=extended_hours, adjusted=adjusted
        )
        values = indicators.macd(
            [point.close for point in history.data_points], fast_window, slow_window, signal_window
        )
        points = [
            MACDPoint(date=bar.date, price=bar.close, macd=value[0], signal=value[1], histogram=value[2])
            for bar, value in zip(history.data_points, values, strict=True)
            if value is not None and bar.close is not None
        ]
        if not points:
            raise DataUnavailableError("Insufficient observations for MACD warm-up")
        return MACDSeries(
            **history.model_dump(exclude={"data_points"}),
            fast_window=fast_window,
            slow_window=slow_window,
            signal_window=signal_window,
            data_points=points,
        )

    def get_bollinger_bands(
        self,
        ticker: str,
        window: int = 20,
        multiplier: float = 2.0,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> BollingerSeries:
        indicators.bollinger([], window, multiplier)
        history = self.history_reader.get_history(
            ticker, period, interval, source=source, extended_hours=extended_hours, adjusted=adjusted
        )
        values = indicators.bollinger([point.close for point in history.data_points], window, multiplier)
        points = [
            BollingerPoint(
                date=bar.date,
                price=bar.close,
                lower_band=value[0],
                middle_band=value[1],
                upper_band=value[2],
                bandwidth_pct=(value[2] - value[0]) / value[1] * 100 if value[1] else None,
            )
            for bar, value in zip(history.data_points, values, strict=True)
            if value is not None and bar.close is not None
        ]
        if not points:
            raise DataUnavailableError("Insufficient observations for Bollinger warm-up")
        return BollingerSeries(
            **history.model_dump(exclude={"data_points"}), window=window, multiplier=multiplier, data_points=points
        )

    def get_technical_indicators(
        self,
        ticker: str,
        period: Period = "1y",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> TechnicalIndicatorsDict:
        from statistics import fmean

        history = self.history_reader.get_history(
            ticker, period, "1d", source=source, extended_hours=extended_hours, adjusted=adjusted
        )
        annual = (
            history
            if period == "1y"
            else self.history_reader.get_history(
                ticker, "1y", "1d", source=history.source, extended_hours=extended_hours, adjusted=adjusted
            )
        )
        highs = [bar.high for bar in annual.data_points if bar.high is not None]
        lows = [bar.low for bar in annual.data_points if bar.low is not None]
        if not highs or not lows:
            raise DataUnavailableError("No high/low observations for the 52-week range")
        closes = [bar.close for bar in history.data_points]
        latest = next(value for value in reversed(closes) if value is not None)
        high, low = max(highs), min(lows)
        volumes = [bar.volume for bar in history.data_points if bar.volume is not None]
        result = {
            **history.model_dump(exclude={"symbol", "data_points"}),
            "current_price": latest,
            "fifty_two_week_high": high,
            "fifty_two_week_low": low,
            "price_position_in_52w_range_percent": (latest - low) / (high - low) * 100 if high != low else None,
            "average_volume": fmean(volumes) if volumes else None,
        }
        for window in (20, 50, 200):
            value = indicators.sma(closes, window)[-1]
            result[f"sma_{window}"] = value
            result[f"price_vs_sma_{window}"] = (latest - value) / value * 100 if value else None
        return cast(TechnicalIndicatorsDict, result)

    def get_volatility_metrics(
        self,
        ticker: str,
        period: Period = "1y",
        annualization_factor: float = 252.0,
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> VolatilityMetricsDict:
        import math
        from statistics import stdev

        if not math.isfinite(annualization_factor) or annualization_factor <= 0:
            raise ValueError("annualization_factor must be finite and positive")
        history = self.history_reader.get_history(
            ticker, period, "1d", source=source, extended_hours=extended_hours, adjusted=adjusted
        )
        # Missing closes break adjacency; never manufacture a return across a gap.
        closes = [bar.close for bar in history.data_points]
        if any(value <= 0 for value in closes if value is not None):
            raise DataUnavailableError("Volatility requires strictly positive closing prices")
        returns = [b / a - 1 for a, b in zip(closes, closes[1:], strict=False) if a is not None and b is not None]
        if len(returns) < 2:
            raise DataUnavailableError("At least three valid closing prices are required for volatility metrics")
        if not all(math.isfinite(value) for value in returns):
            raise ProviderContractError("Historical data produced non-finite returns")
        volatility = stdev(returns)
        annualized = volatility * math.sqrt(annualization_factor)
        if not math.isfinite(volatility) or not math.isfinite(annualized):
            raise ValueError("Requested annualization produced non-finite volatility")
        return cast(
            VolatilityMetricsDict,
            {
                **history.model_dump(exclude={"symbol", "data_points"}),
                "annualization_factor": annualization_factor,
                "daily_volatility": volatility,
                "annualized_volatility": annualized,
                "max_daily_gain_percent": max(returns) * 100,
                "max_daily_loss_percent": min(returns) * 100,
                "positive_days": sum(value > 0 for value in returns),
                "negative_days": sum(value < 0 for value in returns),
                "total_trading_days": len(returns),
                "positive_days_percentage": sum(value > 0 for value in returns) / len(returns) * 100,
            },
        )

    def get_support_resistance_levels(
        self,
        ticker: str,
        period: Period = "6mo",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> SupportResistanceLevelsDict:
        history = self.history_reader.get_history(
            ticker, period, "1d", source=source, extended_hours=extended_hours, adjusted=adjusted
        )
        latest = next(bar.close for bar in reversed(history.data_points) if bar.close is not None)
        highs = sorted((bar.high for bar in history.data_points if bar.high is not None), reverse=True)[:10]
        lows = sorted(bar.low for bar in history.data_points if bar.low is not None)[:10]
        resistance = sorted({value for value in highs if value > latest})[:5]
        support = sorted({value for value in lows if value < latest}, reverse=True)[:5]
        return cast(
            SupportResistanceLevelsDict,
            {
                **history.model_dump(exclude={"symbol", "data_points"}),
                "current_price": latest,
                "resistance_levels": resistance,
                "support_levels": support,
                "nearest_resistance": resistance[0] if resistance else None,
                "nearest_support": support[0] if support else None,
            },
        )
