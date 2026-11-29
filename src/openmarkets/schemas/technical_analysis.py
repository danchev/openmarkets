from datetime import datetime
from typing import Annotated, TypedDict

from pydantic import BaseModel, Field

from openmarkets.schemas.history import PriceAdjustment, PriceSeriesMetadata, PriceSource


class PriceSummaryMetadata(TypedDict):
    source: PriceSource
    adjustment: PriceAdjustment
    period: str
    interval: str
    extended_hours: bool


class SupportResistanceLevelsDict(PriceSummaryMetadata):
    current_price: Annotated[float, "Current market price of the security"]
    resistance_levels: Annotated[list[float], "List of identified resistance price levels"]
    support_levels: Annotated[list[float], "List of identified support price levels"]
    nearest_resistance: Annotated[float | None, "Closest resistance level above current price"]
    nearest_support: Annotated[float | None, "Closest support level below current price"]


class VolatilityMetricsDict(PriceSummaryMetadata):
    annualization_factor: Annotated[float, "Return observations per year used for annualization"]
    daily_volatility: Annotated[float, "Daily volatility as standard deviation of returns"]
    annualized_volatility: Annotated[float, "Annualized volatility (daily volatility * sqrt(annualization_factor))"]
    max_daily_gain_percent: Annotated[float, "Maximum single-day percentage gain"]
    max_daily_loss_percent: Annotated[float, "Maximum single-day percentage loss"]
    positive_days: Annotated[int, "Number of days with positive returns"]
    negative_days: Annotated[int, "Number of days with negative returns"]
    total_trading_days: Annotated[int, "Total number of trading days in the period"]
    positive_days_percentage: Annotated[float, "Percentage of days with positive returns"]


class TechnicalIndicatorsDict(PriceSummaryMetadata):
    current_price: Annotated[float, "Current market price of the security"]
    fifty_two_week_high: Annotated[float, "Highest price in the last 52 weeks"]
    fifty_two_week_low: Annotated[float, "Lowest price in the last 52 weeks"]
    price_position_in_52w_range_percent: Annotated[
        float | None, "Current price position within 52-week range as percentage"
    ]
    average_volume: Annotated[float | None, "Average trading volume"]
    sma_20: Annotated[float | None, "20-day Simple Moving Average"]
    sma_50: Annotated[float | None, "50-day Simple Moving Average"]
    sma_200: Annotated[float | None, "200-day Simple Moving Average"]
    price_vs_sma_20: Annotated[float | None, "Percentage difference between current price and 20-day SMA"]
    price_vs_sma_50: Annotated[float | None, "Percentage difference between current price and 50-day SMA"]
    price_vs_sma_200: Annotated[float | None, "Percentage difference between current price and 200-day SMA"]


class IndicatorPoint(BaseModel):
    date: datetime
    price: float = Field(allow_inf_nan=False)
    value: float = Field(allow_inf_nan=False)


class IndicatorSeries(PriceSeriesMetadata):
    indicator: str
    window: int
    calculation: str
    observation_policy: str = "No resampling or filling; gaps restart warm-up; warm-up omitted"
    data_points: list[IndicatorPoint]


class MACDPoint(BaseModel):
    date: datetime
    price: float = Field(allow_inf_nan=False)
    macd: float = Field(allow_inf_nan=False)
    signal: float = Field(allow_inf_nan=False)
    histogram: float = Field(allow_inf_nan=False)


class MACDSeries(PriceSeriesMetadata):
    fast_window: int
    slow_window: int
    signal_window: int
    calculation: str = "SMA-seeded EMAs; alpha=2/(window+1); signal EMA seeded from MACD observations"
    observation_policy: str = "No resampling or filling; gaps restart warm-up; warm-up omitted"
    data_points: list[MACDPoint]


class BollingerPoint(BaseModel):
    date: datetime
    price: float = Field(allow_inf_nan=False)
    lower_band: float = Field(allow_inf_nan=False)
    middle_band: float = Field(allow_inf_nan=False)
    upper_band: float = Field(allow_inf_nan=False)
    bandwidth_pct: float | None = Field(None, allow_inf_nan=False)


class BollingerSeries(PriceSeriesMetadata):
    window: int
    multiplier: float
    calculation: str = "SMA center; population standard deviation (ddof=0); bands=mean +/- multiplier*std"
    observation_policy: str = "No resampling or filling; gaps restart warm-up; warm-up omitted"
    data_points: list[BollingerPoint]
