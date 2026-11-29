from pydantic import BaseModel, Field, field_validator

from openmarkets.core.constants import SECTOR_INDUSTRY_MAPPING as SECTOR_INDUSTRY_MAPPING
from openmarkets.core.constants import SectorEnum as SectorEnum


class SectorOverview(BaseModel):
    """
    Sector Overview Schema
    """

    companies_count: int = Field(..., description="Number of companies in the sector", alias="companies_count")
    market_cap: int = Field(..., description="Total market capitalization of the sector", alias="market_cap")
    message_board_id: str = Field(..., description="Message board identifier", alias="message_board_id")
    description: str = Field(..., description="Sector description", alias="description")
    industries_count: int = Field(..., description="Number of industries in the sector", alias="industries_count")
    market_weight: float = Field(..., description="Market weight of the sector", alias="market_weight")
    employee_count: int = Field(..., description="Total number of employees in the sector", alias="employee_count")


def _nan_to_none(value: object) -> object:
    """Map a float NaN to None, passing through everything else unchanged.

    yfinance reads these values from pandas objects that use float NaN, not
    None, to mark a missing string. That NaN survives
    ``DataFrame.to_dict()`` and ``dict.items()`` and reaches the model as a
    raw float, which pydantic's ``str`` validation rejects outright rather
    than treating as absent.

    Applied via the explicit ``_NAN_TOLERANT_TEXT_FIELDS`` list on each
    model rather than a wildcard validator: a wildcard would also catch
    required float fields such as ``market_weight``, turning a NaN weight
    into None and failing its non-optional validation instead of letting
    float validation handle it.
    """
    if isinstance(value, float) and value != value:  # NaN is the only float that is != itself
        return None
    return value


#: Text fields on the sector/industry listing models that yfinance may
#: return as a pandas NaN. Keep every optional text field on those models
#: listed here - an earlier fix widened three such fields to `str | None`
#: but wired the validator to only two, leaving
#: SectorTopMutualFundsEntry.name still raising on real data.
_NAN_TOLERANT_TEXT_FIELDS = ("name", "rating")


class SectorTopCompaniesEntry(BaseModel):
    """
    Sector Top Companies Entry Schema
    """

    symbol: str = Field(..., description="Company ticker symbol")
    name: str | None = Field(None, description="Company name, absent for some companies")
    rating: str | None = Field(None, description="Company rating, absent for some companies")
    market_weight: float = Field(..., description="Market weight", alias="market weight")

    @field_validator(*_NAN_TOLERANT_TEXT_FIELDS, mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: object) -> object:
        return _nan_to_none(value)


class SectorTopETFsEntry(BaseModel):
    """
    Sector Top ETFs Entry Schema
    """

    symbol: str = Field(..., description="ETF ticker symbol")
    name: str | None = Field(None, description="ETF name, absent for some ETFs")

    @field_validator("name", mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: object) -> object:
        return _nan_to_none(value)


class SectorTopMutualFundsEntry(BaseModel):
    """
    Sector Top Mutual Funds Entry Schema
    """

    symbol: str = Field(..., description="Mutual Fund ticker symbol")
    name: str | None = Field(None, description="Mutual Fund name, absent for some funds")

    @field_validator("name", mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: object) -> object:
        return _nan_to_none(value)


class IndustryOverview(BaseModel):
    """
    Industry Overview Schema
    """

    companies_count: int = Field(..., description="Number of companies in the industry", alias="companies_count")
    market_cap: int = Field(..., description="Total market capitalization of the industry", alias="market_cap")
    message_board_id: str = Field(..., description="Message board identifier", alias="message_board_id")
    description: str = Field(..., description="Industry description", alias="description")
    industries_count: int | None = Field(None, description="Number of sub-industries", alias="industries_count")
    market_weight: float = Field(..., description="Market weight of the industry", alias="market_weight")
    employee_count: int = Field(..., description="Total number of employees in the industry", alias="employee_count")


class IndustryTopCompaniesEntry(BaseModel):
    """
    Industry Top Companies Entry Schema
    """

    symbol: str = Field(..., description="Company ticker symbol")
    name: str | None = Field(None, description="Company name, absent for some companies")
    rating: str | None = Field(None, description="Company rating, absent for some companies")
    market_weight: float = Field(..., description="Market weight", alias="market weight")

    @field_validator("name", "rating", mode="before")
    @classmethod
    def _normalize_optional_text(cls, value: object) -> object:
        return _nan_to_none(value)


class IndustryResearchReportEntry(BaseModel):
    """
    Industry Research Report Entry Schema
    """

    id: str = Field(..., description="Research report ID")
    head_html: str = Field(..., description="Research report headline", alias="headHtml")
    provider: str = Field(..., description="Research report provider")
    target_price: float | str | None = Field(None, description="Target price", alias="targetPrice")
    target_price_status: str | None = Field(None, description="Target price status", alias="targetPriceStatus")
    investment_rating: str | None = Field(None, description="Investment rating", alias="investmentRating")
    report_date: str | None = Field(None, description="Report date", alias="reportDate")
    report_title: str = Field(..., description="Report title", alias="reportTitle")
    report_type: str = Field(..., description="Report type", alias="reportType")

    @field_validator("target_price", mode="before")
    def validate_target_price(cls, v):
        if v is None:
            return v
        try:
            return float(v)
        except Exception:
            return None


class IndustryTopGrowthCompaniesEntry(BaseModel):
    """
    Industry Top Growth Companies Entry Schema
    """

    symbol: str = Field(..., description="Company ticker symbol")
    name: str | None = Field(None, description="Company name, absent for some regional listings")
    ytd_return: float | None = Field(
        None,
        description="Year-to-date return, absent for some regional listings",
        alias="ytd return",
        allow_inf_nan=False,
    )
    growth_estimate: float = Field(..., description="Growth Estimate", alias="growth estimate", allow_inf_nan=False)

    _normalize_missing = field_validator("name", "ytd_return", mode="before")(_nan_to_none)


class IndustryTopPerformingCompaniesEntry(BaseModel):
    """
    Industry Top Growth Companies Entry Schema
    """

    symbol: str = Field(..., description="Company ticker symbol")
    name: str | None = Field(None, description="Company name, absent for some regional listings")
    ytd_return: float | None = Field(
        None,
        description="Year-to-date return, absent for some regional listings",
        alias="ytd return",
        allow_inf_nan=False,
    )
    last_price: float = Field(..., description="Last Price", alias="last price", allow_inf_nan=False)
    target_price: float | None = Field(
        None,
        description="Analyst target price, absent when unavailable",
        alias="target price",
        allow_inf_nan=False,
    )

    _normalize_missing = field_validator("name", "ytd_return", "target_price", mode="before")(_nan_to_none)
