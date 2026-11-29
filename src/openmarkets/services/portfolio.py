from typing import Annotated

from curl_cffi.requests import Session
from pydantic import Field

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.types import AnnualizationFactor, Period
from openmarkets.repositories.portfolio import PortfolioRepository, QuantPortfolioRepository
from openmarkets.schemas.portfolio import (
    BacktestResult,
    CorrelationMatrixResult,
    DrawdownSeriesResult,
    FactorExposuresResult,
    PortfolioAllocationResult,
    PortfolioRiskMetrics,
    RollingBetaSeries,
)
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class PortfolioService(ServiceAdapter):
    """Service layer for quantitative portfolio risk analysis, asset allocation, and algorithmic backtesting.

    Provides computational methods for calculating multi-asset Sharpe/Sortino ratios,
    Value-at-Risk (VaR/CVaR), correlation matrices, Risk Parity and Markowitz Minimum Variance
    allocations, rolling Beta sensitivities, multi-factor regressions, and rule-based strategy backtests.
    """

    def __init__(
        self,
        repository: PortfolioRepository | None = None,
        session: Session | None = None,
        *,
        runtime: ProviderRuntime | None = None,
    ) -> None:
        """Initialize the PortfolioService.

        Args:
            repository: Repository instance for data and analytics. Defaults to QuantPortfolioRepository.
            session: HTTP session for requests.
        """
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else QuantPortfolioRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> PortfolioRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    @service_cached(ttl=300.0)
    def calculate_portfolio_risk_metrics(
        self,
        tickers: Annotated[
            list[str],
            Field(min_length=1, description="List of asset tickers in the portfolio"),
        ],
        weights: Annotated[
            list[float] | None,
            Field(
                min_length=1,
                description="Optional list of non-negative portfolio weights, normalized to sum to 1.0",
            ),
        ] = None,
        benchmark: Annotated[
            str, Field(description="Benchmark ticker symbol used to calculate Beta and Alpha (e.g. 'SPY', 'QQQ')")
        ] = "SPY",
        period: Annotated[Period, Field(description="Historical lookback period")] = "1y",
        risk_free_rate: Annotated[
            float,
            Field(
                gt=-1, allow_inf_nan=False, description="Effective annual risk-free interest rate (e.g. 0.045 for 4.5%)"
            ),
        ] = 0.045,
        annualization_factor: AnnualizationFactor = 252.0,
    ) -> PortfolioRiskMetrics:
        """Calculate comprehensive quantitative risk and performance metrics for a multi-asset portfolio.

        Computes Annualized Return, Annualized Volatility, Sharpe Ratio, Sortino Ratio, Calmar Ratio,
        Max Drawdown, Per-observation Historical Value-at-Risk (VaR 95% & 99%), Expected Shortfall (CVaR 95% & 99%),
        Beta, and Jensen's Alpha against a benchmark.

        Assumes frictionless daily rebalancing to the supplied target weights,
        using the assets' common price history and an explicit observations-per-year annualization factor (252 by default; 365 for calendar-day data).
        VaR is linearly interpolated; ES uses exact empirical tail probability mass.
        Both report signed returns (losses negative). Annualized Sharpe and volatility
        assume uncorrelated period returns; the effective risk-free rate is constant.

        Args:
            tickers: Asset ticker symbols.
            weights: Portfolio weights.
            benchmark: Benchmark symbol.
            period: Lookback duration.
            risk_free_rate: Risk-free rate.

        Returns:
            PortfolioRiskMetrics object with risk-adjusted performance breakdown.
        """
        return self.repository.calculate_portfolio_risk(
            tickers=tickers,
            weights=weights,
            benchmark=benchmark,
            period=period,
            risk_free_rate=risk_free_rate,
            annualization_factor=annualization_factor,
        )

    @tool
    @service_cached(ttl=300.0)
    def calculate_asset_correlation_matrix(
        self,
        tickers: Annotated[
            list[str],
            Field(min_length=1, description="List of asset tickers to correlate"),
        ],
        period: Annotated[Period, Field(description="Historical lookback period")] = "1y",
        annualization_factor: AnnualizationFactor = 252.0,
    ) -> CorrelationMatrixResult:
        """Calculate pairwise correlation matrix and annualized covariance matrix across a basket of assets.

        Evaluates diversification benefits and cross-asset correlations (-1.0 to +1.0) across equities,
        ETFs, crypto, commodities, and fixed income.

        Args:
            tickers: Asset symbols to compare.
            period: Lookback timespan.

        Returns:
            CorrelationMatrixResult with correlation and covariance matrices.
        """
        return self.repository.calculate_correlation_matrix(
            tickers=tickers, period=period, annualization_factor=annualization_factor
        )

    @tool
    @service_cached(ttl=300.0)
    def calculate_risk_parity_weights(
        self,
        tickers: Annotated[
            list[str],
            Field(min_length=1, description="List of asset tickers to allocate"),
        ],
        period: Annotated[Period, Field(description="Historical lookback period used to measure volatility")] = "1y",
        annualization_factor: AnnualizationFactor = 252.0,
    ) -> PortfolioAllocationResult:
        """Calculate equal-risk-contribution risk parity allocation weights.

        Solves for equal contributions using the full sample covariance matrix and
        reports each asset's actual covariance-based contribution to portfolio risk.
        Requires positive asset volatility and numerically attributable portfolio risk.

        Args:
            tickers: Asset symbols to allocate.
            period: Historical volatility lookback duration.

        Returns:
            PortfolioAllocationResult with recommended percentage weights.
        """
        return self.repository.calculate_risk_parity_weights(
            tickers=tickers, period=period, annualization_factor=annualization_factor
        )

    @tool
    @service_cached(ttl=300.0)
    def calculate_minimum_variance_portfolio(
        self,
        tickers: Annotated[
            list[str],
            Field(min_length=1, description="List of asset tickers to optimize"),
        ],
        period: Annotated[Period, Field(description="Historical lookback period")] = "1y",
        annualization_factor: AnnualizationFactor = 252.0,
    ) -> PortfolioAllocationResult:
        """Calculate Markowitz numerical Minimum Variance portfolio allocation weights.

        Solves for long-only asset weights that minimize overall portfolio variance using the empirical
        covariance matrix. Relative risk contributions are null at numerically zero portfolio variance.

        Args:
            tickers: Asset symbols.
            period: Lookback duration for covariance estimation.

        Returns:
            PortfolioAllocationResult with minimum variance asset weights.
        """
        return self.repository.calculate_minimum_variance_portfolio(
            tickers=tickers, period=period, annualization_factor=annualization_factor
        )

    @tool
    @service_cached(ttl=300.0)
    def calculate_rolling_beta(
        self,
        ticker: Annotated[str, Field(description="Asset ticker symbol to analyze (e.g. 'NVDA', 'TSLA')")],
        benchmark: Annotated[str, Field(description="Benchmark ticker (e.g. 'SPY', 'QQQ')")] = "SPY",
        window: Annotated[int, Field(ge=2, description="Rolling calculation window in trading days")] = 60,
        period: Annotated[Period, Field(description="Historical lookback period")] = "2y",
    ) -> RollingBetaSeries:
        """Calculate historical rolling window Beta sensitivity series against a benchmark.

        Reveals how an asset's market correlation and systematic risk exposure have evolved over time.

        Args:
            ticker: Asset symbol.
            benchmark: Benchmark symbol.
            window: Rolling window length in days.
            period: Lookback duration.

        Returns:
            RollingBetaSeries with chronological rolling beta values.
        """
        return self.repository.calculate_rolling_beta(
            ticker=ticker,
            benchmark=benchmark,
            window=window,
            period=period,
        )

    @tool
    @service_cached(ttl=300.0)
    def calculate_drawdown_series(
        self,
        tickers: Annotated[
            list[str],
            Field(min_length=1, description="List of asset tickers in portfolio"),
        ],
        weights: Annotated[
            list[float] | None,
            Field(min_length=1, description="Optional portfolio allocation weights list"),
        ] = None,
        period: Annotated[Period, Field(description="Historical lookback period")] = "2y",
    ) -> DrawdownSeriesResult:
        """Calculate historical underwater drawdown curve and maximum peak-to-trough decline series.

        Evaluates historical capital drawdown depths and recovery timelines from previous peaks.

        Args:
            tickers: Portfolio asset tickers.
            weights: Portfolio weights.
            period: Lookback duration.

        Returns:
            DrawdownSeriesResult with underwater percentage drawdown points.
        """
        return self.repository.calculate_drawdown_series(tickers=tickers, weights=weights, period=period)

    @tool
    @service_cached(ttl=300.0)
    def backtest_trend_following_strategy(
        self,
        ticker: Annotated[str, Field(description="Asset ticker symbol to backtest (e.g. 'AAPL', 'NVDA', 'SPY')")],
        fast_window: Annotated[int, Field(ge=1, description="Fast moving average window in trading days")] = 50,
        slow_window: Annotated[int, Field(ge=2, description="Slow moving average window in trading days")] = 200,
        period: Annotated[Period, Field(description="Backtest duration")] = "5y",
        initial_capital: Annotated[float, Field(gt=0, description="Starting cash capital in USD")] = 10000.0,
        slippage_bps: Annotated[
            float, Field(ge=0, lt=10000, description="Execution slippage charged per entry or exit in basis points")
        ] = 0.0,
    ) -> BacktestResult:
        """Execute Moving Average Crossover (Golden Cross / Death Cross) rule-based strategy backtest.

        Enters long position when fast MA crosses above slow MA; exits to cash when fast MA crosses below slow MA.
        Calculates cumulative return, CAGR, benchmark buy & hold comparison, win rate, profit factor, and equity curve.
        Strategy and benchmark share the full input-history evaluation period. Warmup is spent in zero-yield cash.
        Signals execute at the next close; costs are proportional equity haircuts per entry/exit.
        The buy-and-hold benchmark is gross of costs.

        Args:
            ticker: Asset ticker.
            fast_window: Fast SMA period in days.
            slow_window: Slow SMA period in days.
            period: Backtest timespan.
            initial_capital: Starting capital in USD.
            slippage_bps: Slippage charged per entry or exit, in basis points.

        Returns:
            BacktestResult with complete trade log and performance statistics.
        """
        if fast_window >= slow_window:
            raise ValueError("fast_window must be smaller than slow_window")
        return self.repository.backtest_trend_following_strategy(
            ticker=ticker,
            fast_window=fast_window,
            slow_window=slow_window,
            period=period,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
        )

    @tool
    @service_cached(ttl=300.0)
    def backtest_mean_reversion_strategy(
        self,
        ticker: Annotated[str, Field(description="Asset ticker symbol to backtest (e.g. 'AAPL', 'MSFT', 'SPY')")],
        rsi_window: Annotated[int, Field(ge=2, description="RSI calculation window in days")] = 14,
        oversold_threshold: Annotated[
            float, Field(ge=0, le=100, description="RSI level to trigger position entry")
        ] = 30.0,
        overbought_threshold: Annotated[
            float, Field(ge=0, le=100, description="RSI level to trigger position exit to cash")
        ] = 70.0,
        period: Annotated[Period, Field(description="Backtest duration")] = "2y",
        initial_capital: Annotated[float, Field(gt=0, description="Starting cash capital in USD")] = 10000.0,
        slippage_bps: Annotated[
            float, Field(ge=0, lt=10000, description="Execution slippage charged per entry or exit in basis points")
        ] = 0.0,
    ) -> BacktestResult:
        """Execute Relative Strength Index (RSI) Mean-Reversion strategy backtest.

        Enters long when RSI drops below oversold threshold; exits to cash when RSI exceeds overbought threshold.
        Evaluates trade win rate, profit factor, max drawdown, and equity progression.
        Strategy and gross buy-and-hold share the full input history, including zero-yield cash during warmup.
        Signals execute at the next close; costs are proportional equity haircuts per entry/exit.

        Args:
            ticker: Asset ticker.
            rsi_window: RSI calculation window in days.
            oversold_threshold: RSI buy trigger level.
            overbought_threshold: RSI sell trigger level.
            period: Backtest timespan.
            initial_capital: Starting capital in USD.
            slippage_bps: Slippage charged per entry or exit, in basis points.

        Returns:
            BacktestResult with performance metrics and closed trades.
        """
        if oversold_threshold >= overbought_threshold:
            raise ValueError("oversold_threshold must be smaller than overbought_threshold")
        return self.repository.backtest_mean_reversion_strategy(
            ticker=ticker,
            rsi_window=rsi_window,
            oversold_threshold=oversold_threshold,
            overbought_threshold=overbought_threshold,
            period=period,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
        )

    @tool
    @service_cached(ttl=300.0)
    def calculate_factor_exposures(
        self,
        ticker: Annotated[str, Field(description="Asset ticker symbol to analyze (e.g. 'AAPL', 'NVDA', 'ARKK')")],
        period: Annotated[Period, Field(description="Regression lookback period")] = "2y",
        annualization_factor: AnnualizationFactor = 252.0,
    ) -> FactorExposuresResult:
        """Calculate descriptive raw-return regression exposures against benchmark ETFs.

        Regresses asset returns against Market (SPY), Tech Growth (QQQ), Small-Cap (IWM), Treasuries (TLT),
        and Gold (GLD) to estimate ETF loadings, an annualized raw-return intercept, and R-squared.
        The intercept is not Jensen's Alpha, and the ETF returns are not Fama–French long-short factors.
        T-statistics use Newey–West standard errors; they do not establish causation or predictive value.

        Args:
            ticker: Asset ticker.
            period: Lookback timespan.

        Returns:
            FactorExposuresResult with estimated factor betas and model statistics.
        """
        return self.repository.calculate_factor_exposures(
            ticker=ticker, period=period, annualization_factor=annualization_factor
        )


portfolio_service = PortfolioService()
