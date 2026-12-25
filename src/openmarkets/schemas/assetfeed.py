"""Daily post counts and sentiment from AssetFeed."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

AssetClass = Literal["stock", "etf", "crypto", "forex", "commodity"]
AssetFeedDays = Literal[3, 7, 14, 30, 90, 180, 365]
SeriesKind = Literal["mentions", "index"]


class AssetFeedPoint(BaseModel):
    """One UTC day. A null value means the day has no reading; it is not zero."""

    model_config = ConfigDict(allow_inf_nan=False)

    date: date
    value: StrictInt | StrictFloat | None = Field(ge=0)


class AssetFeedSeries(BaseModel):
    """A daily series for one asset, with its most recent day that has a value."""

    asset_class: AssetClass
    identifier: str
    name: str
    unit: str
    series: list[AssetFeedPoint] = Field(min_length=1)
    latest_date: date | None
    latest_value: int | float | None
