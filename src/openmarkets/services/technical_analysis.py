"""Service layer for technical analysis operations.

Provides business logic for retrieving technical indicators, volatility metrics,
support and resistance levels for stock analysis. Acts as an intermediary between
the MCP tools layer and repository layer.
"""

from typing import Annotated

from curl_cffi.requests import Session
from pydantic import Field

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import AnnualizationFactor, Interval, Period, Ticker
from openmarkets.repositories.indicators import TechnicalIndicatorRepository
from openmarkets.schemas.history import PriceSource
from openmarkets.schemas.technical_analysis import (
    BollingerSeries,
    IndicatorSeries,
    MACDSeries,
    SupportResistanceLevelsDict,
    TechnicalIndicatorsDict,
    VolatilityMetricsDict,
)
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool

PositiveWindow = Annotated[int, Field(ge=1, le=1000)]
RSIWindow = Annotated[int, Field(ge=2, le=1000)]


class TechnicalAnalysisService(ServiceAdapter):
    """
    Service layer for technical analysis business logic.
    Provides methods to retrieve technical indicators, volatility metrics, and support/resistance levels for a given ticker.
    """

    def __init__(
        self,
        repository: TechnicalIndicatorRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ):
        """Initialize the TechnicalAnalysisService.

        Args:
            repository: Shared local calculations over routed history.
            session: HTTP session for requests.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else TechnicalIndicatorRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> TechnicalIndicatorRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    def get_technical_indicators(
        self,
        ticker: Ticker,
        period: Period = "1y",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> TechnicalIndicatorsDict:
        """
        Retrieve technical indicators for a given ticker and period.

        Args:
            ticker (str): The symbol of the security.
            period (str, optional): Time period for indicators (e.g., '6mo'). Defaults to '1y'.

        Returns:
            TechnicalIndicatorsDict: Technical indicators data.
        """
        return self.repository.get_technical_indicators(
            ticker,
            period,
            source=self.resolve_source("get_technical_indicators", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    def get_volatility_metrics(
        self,
        ticker: Ticker,
        period: Period = "1y",
        annualization_factor: AnnualizationFactor = 252.0,
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> VolatilityMetricsDict:
        """
        Retrieve volatility metrics for a given ticker and period.

        Args:
            ticker (str): The symbol of the security.
            period (str, optional): Time period for metrics (e.g., '1y'). Defaults to '1y'.

        Returns:
            VolatilityMetricsDict: Volatility metrics data.
        """
        return self.repository.get_volatility_metrics(
            ticker,
            period,
            annualization_factor=annualization_factor,
            source=self.resolve_source("get_volatility_metrics", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    def get_support_resistance_levels(
        self,
        ticker: Ticker,
        period: Period = "6mo",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> SupportResistanceLevelsDict:
        """
        Retrieve support and resistance levels for a given ticker and period.

        Args:
            ticker (str): The symbol of the security.
            period (str, optional): Time period for levels (e.g., '6mo'). Defaults to '6mo'.

        Returns:
            SupportResistanceLevelsDict: Support and resistance levels data.
        """
        return self.repository.get_support_resistance_levels(
            ticker,
            period,
            source=self.resolve_source("get_support_resistance_levels", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    @service_cached(ttl=300.0)
    def get_sma(
        self,
        ticker: Ticker,
        window: PositiveWindow = 50,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> IndicatorSeries:
        """Calculate a simple moving-average series from observed closes.

        Compute locally with the same conventions for Yahoo and WSJ inputs.
        Results identify source, adjustment policy, and warm-up handling.
        """
        return self.repository.get_line(
            ticker,
            "sma",
            window,
            period,
            interval,
            source=self.resolve_source("get_sma", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    @service_cached(ttl=300.0)
    def get_ema(
        self,
        ticker: Ticker,
        window: PositiveWindow = 20,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> IndicatorSeries:
        """Calculate an exponential moving-average series using an SMA seed.

        Compute locally with the same conventions for Yahoo and WSJ inputs.
        Results identify source, adjustment policy, and warm-up handling.
        """
        return self.repository.get_line(
            ticker,
            "ema",
            window,
            period,
            interval,
            source=self.resolve_source("get_ema", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    @service_cached(ttl=300.0)
    def get_rsi(
        self,
        ticker: Ticker,
        window: RSIWindow = 14,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> IndicatorSeries:
        """Calculate Wilder RSI; a flat window has RSI 50.

        Compute locally with the same conventions for Yahoo and WSJ inputs.
        Results identify source, adjustment policy, and warm-up handling.
        """
        return self.repository.get_line(
            ticker,
            "rsi",
            window,
            period,
            interval,
            source=self.resolve_source("get_rsi", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    @service_cached(ttl=300.0)
    def get_macd(
        self,
        ticker: Ticker,
        fast_window: PositiveWindow = 12,
        slow_window: PositiveWindow = 26,
        signal_window: PositiveWindow = 9,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> MACDSeries:
        """Calculate MACD, signal and histogram with locally computed SMA-seeded EMAs.

        Both price sources use identical calculations; results identify the
        source and adjustment policy. Warm-up observations are omitted.
        """
        return self.repository.get_macd(
            ticker,
            fast_window,
            slow_window,
            signal_window,
            period,
            interval,
            source=self.resolve_source("get_macd", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )

    @tool
    @service_cached(ttl=300.0)
    def get_bollinger_bands(
        self,
        ticker: Ticker,
        window: PositiveWindow = 20,
        multiplier: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 2.0,
        period: Period = "1y",
        interval: Interval = "1d",
        *,
        source: PriceSource | None = None,
        extended_hours: bool = False,
        adjusted: bool = False,
    ) -> BollingerSeries:
        """Calculate Bollinger Bands using a simple mean and population standard deviation.

        Both price sources use identical calculations; results identify the
        source and adjustment policy. Warm-up observations are omitted.
        """
        return self.repository.get_bollinger_bands(
            ticker,
            window,
            multiplier,
            period,
            interval,
            source=self.resolve_source("get_bollinger_bands", source),
            extended_hours=extended_hours,
            adjusted=adjusted,
        )


technical_analysis_service = TechnicalAnalysisService()
