from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator

from openmarkets.schemas.common import not_a_flag
from openmarkets.schemas.history import PriceAdjustment, PriceSource


class MarketType(str, Enum):
    """Markets available for market summaries."""

    US = "US"
    GB = "GB"
    ASIA = "ASIA"
    EUROPE = "EUROPE"
    RATES = "RATES"
    COMMODITIES = "COMMODITIES"
    CURRENCIES = "CURRENCIES"
    CRYPTOCURRENCIES = "CRYPTOCURRENCIES"


class MarketStatusRegion(str, Enum):
    """Regions for which Yahoo reports a market session status."""

    US = "US"


class SummaryEntry(BaseModel):
    """Schema for exchange information."""

    language: str | None = Field(None, description="Language", alias="language")
    region: str | None = Field(None, description="Region", alias="region")
    quote_type: str | None = Field(None, description="Quote type", alias="quoteType")
    type_disp: str | None = Field(None, description="Type display", alias="typeDisp")
    quote_source_name: str | None = Field(None, description="Quote source name", alias="quoteSourceName")
    triggerable: bool | None = Field(None, description="Is triggerable", alias="triggerable")
    custom_price_alert_confidence: str | None = Field(
        None, description="Custom price alert confidence", alias="customPriceAlertConfidence"
    )
    contract_symbol: bool | None = Field(None, description="Is contract symbol", alias="contractSymbol")
    head_symbol_as_string: str | None = Field(None, description="Head symbol as string", alias="headSymbolAsString")
    short_name: str | None = Field(None, description="Short name", alias="shortName")
    regular_market_change: float | None = Field(None, description="Regular market change", alias="regularMarketChange")
    regular_market_change_percent: float | None = Field(
        None, description="Regular market change percent", alias="regularMarketChangePercent"
    )
    regular_market_time: int | None = Field(
        None, description="Regular market time (timestamp)", alias="regularMarketTime"
    )
    regular_market_price: float | None = Field(None, description="Regular market price", alias="regularMarketPrice")
    regular_market_previous_close: float | None = Field(
        None, description="Regular market previous close", alias="regularMarketPreviousClose"
    )
    exchange: str | None = Field(None, description="Exchange name", alias="exchange")
    market: str | None = Field(None, description="Market name", alias="market")
    full_exchange_name: str | None = Field(None, description="Full exchange name", alias="fullExchangeName")
    market_state: str | None = Field(None, description="Market state", alias="marketState")
    source_interval: int | None = Field(None, description="Source interval", alias="sourceInterval")
    exchange_data_delayed_by: int | None = Field(
        None, description="Exchange data delayed by (ms)", alias="exchangeDataDelayedBy"
    )
    exchange_timezone_name: str | None = Field(None, description="Exchange timezone name", alias="exchangeTimezoneName")
    exchange_timezone_short_name: str | None = Field(
        None, description="Exchange timezone short name", alias="exchangeTimezoneShortName"
    )
    gmt_offset_milliseconds: int | None = Field(None, description="GMT offset in ms", alias="gmtOffSetMilliseconds")
    esg_populated: bool | None = Field(None, description="ESG populated", alias="esgPopulated")
    tradeable: bool | None = Field(None, description="Is tradeable", alias="tradeable")
    crypto_tradeable: bool | None = Field(None, description="Is crypto tradeable", alias="cryptoTradeable")
    has_pre_post_market_data: bool | None = Field(
        None, description="Has pre/post market data", alias="hasPrePostMarketData"
    )
    first_trade_date_milliseconds: int | None = Field(
        None, description="First trade date (ms)", alias="firstTradeDateMilliseconds"
    )
    symbol: str | None = Field(None, description="Symbol", alias="symbol")


class MarketStatus(BaseModel):
    """Schema for market status information."""

    id: str | None = Field(None, description="Market ID", alias="id")
    name: str | None = Field(None, description="Market name", alias="name")
    status: str | None = Field(None, description="Market status", alias="status")
    yfit_market_id: str | None = Field(None, description="Yahoo Finance market ID", alias="yfit_market_id")
    close: datetime | None = Field(None, description="Market close time", alias="close")
    message: str | None = Field(None, description="Status message", alias="message")
    open: datetime | None = Field(None, description="Market open time", alias="open")
    yfit_market_status: str | None = Field(None, description="Yahoo Finance market status", alias="yfit_market_status")
    timezone: dict | None = Field(None, description="Timezone info", alias="timezone")
    # tz: Optional[Any] = Field(None, description="Timezone object", alias="tz")


class MarketSummary(BaseModel):
    """Schema for a summary of markets."""

    summary: dict[str, SummaryEntry] | None = Field(None, description="Dictionary of market summaries", alias="summary")


class GlobalIndexQuote(BaseModel):
    """Latest observed daily level for a benchmark index or volatility metric."""

    source: PriceSource = "wsj"
    adjustment: PriceAdjustment = "wsj_native"
    symbol: str = Field(..., description="Index symbol alias (e.g. 'SPX', 'DAX', 'VIX')")
    name: str = Field(..., description="Full index name")
    region: str = Field(..., description="Geographic market region (e.g. 'US', 'Europe', 'Asia')")
    # Strict: lax validation would read True as the level 1.0 and parse numeric strings.
    value: float = Field(..., strict=True, description="Current/latest index level")
    unit: str = Field("Index", description="Unit of measurement")
    date: str = Field(..., description="Effective date / timestamp string")

    @field_validator("value", mode="before")
    @classmethod
    def number_not_flag(cls, value: object) -> object:
        return not_a_flag(value)

    @model_validator(mode="after")
    def consistent_source_adjustment(self) -> "GlobalIndexQuote":
        if not self.adjustment.startswith(f"{self.source}_"):
            raise ValueError("Price adjustment policy does not match the reported source")
        return self


class GlobalMarketSnapshot(BaseModel):
    """Snapshot of major global equity benchmark indices and volatility."""

    source: PriceSource = "wsj"
    adjustment: PriceAdjustment = "wsj_native"
    as_of: str = Field(..., description="Snapshot UTC date / time")
    indices: list[GlobalIndexQuote] = Field(default_factory=list, description="List of major global benchmark indices")
    missing_symbols: list[str] = Field(
        default_factory=list, description="Requested indices without a usable observation"
    )
    component_errors: dict[str, str] = Field(
        default_factory=dict, description="Provider error classification for each failed index"
    )

    @model_validator(mode="after")
    def consistent_source_adjustment(self) -> "GlobalMarketSnapshot":
        if not self.adjustment.startswith(f"{self.source}_"):
            raise ValueError("Price adjustment policy does not match the reported source")
        return self
