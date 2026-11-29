"""Provider-neutral price observations with explicit source and adjustment policy."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from openmarkets.schemas.common import observation_datetime

PriceSource = Literal["yahoo", "wsj"]
PriceAdjustment = Literal["yahoo_split_adjusted", "yahoo_split_dividend_adjusted", "wsj_native"]


class PriceBar(BaseModel):
    date: datetime
    open: float | None = Field(None, allow_inf_nan=False, strict=True)
    high: float | None = Field(None, allow_inf_nan=False, strict=True)
    low: float | None = Field(None, allow_inf_nan=False, strict=True)
    close: float | None = Field(None, allow_inf_nan=False, strict=True)
    volume: float | None = Field(None, ge=0, allow_inf_nan=False, strict=True)
    dividends: float | None = Field(None, allow_inf_nan=False, strict=True)
    stock_splits: float | None = Field(None, allow_inf_nan=False, strict=True)

    @field_validator("date", mode="before")
    @classmethod
    def actual_observation_date(cls, value: object) -> datetime:
        return observation_datetime(value)


class PriceSeriesMetadata(BaseModel):
    symbol: str
    source: PriceSource
    adjustment: PriceAdjustment
    period: str
    interval: str
    extended_hours: bool

    @model_validator(mode="after")
    def consistent_source_adjustment(self) -> "PriceSeriesMetadata":
        if (self.source == "wsj") != (self.adjustment == "wsj_native"):
            raise ValueError("Price adjustment policy does not match the reported source")
        return self


class PriceHistory(PriceSeriesMetadata):
    data_points: list[PriceBar]
