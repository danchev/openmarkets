"""Provider-neutral price observations with explicit source and adjustment policy."""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

from openmarkets.schemas.common import not_a_flag, observation_datetime

# Providers are plugins, so sources are open names rather than a closed set.
# Each server narrows tool arguments to its enabled sources at registration.
PriceSource = str
# Adjustment policy "<source>_<policy>", such as "yahoo_split_adjusted". The
# source chooses the policy name, except for the one below.
PriceAdjustment = str
# Prices adjusted for both splits and dividends. This policy is the answer to
# an ``adjusted=True`` request and to no other request, for every source.
SPLIT_DIVIDEND_ADJUSTED = "split_dividend_adjusted"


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

    @field_validator("open", "high", "low", "close", "volume", "dividends", "stock_splits", mode="before")
    @classmethod
    def number_not_flag(cls, value: object) -> object:
        return not_a_flag(value)


class PriceSeriesMetadata(BaseModel):
    symbol: str
    source: PriceSource
    adjustment: PriceAdjustment
    period: str
    interval: str
    extended_hours: bool

    @model_validator(mode="after")
    def consistent_source_adjustment(self) -> "PriceSeriesMetadata":
        if not self.adjustment.startswith(f"{self.source}_"):
            raise ValueError("Price adjustment policy does not match the reported source")
        return self

    @property
    def dividend_adjusted(self) -> bool:
        """Whether the prices are adjusted for dividends as well as splits."""
        return self.adjustment == f"{self.source}_{SPLIT_DIVIDEND_ADJUSTED}"


class PriceHistory(PriceSeriesMetadata):
    data_points: list[PriceBar]
