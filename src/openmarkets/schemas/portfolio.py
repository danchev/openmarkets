"""Pydantic schemas for quantitative portfolio risk analytics, asset allocation, and strategy backtesting."""

from pydantic import BaseModel, ConfigDict, Field


class CalculationAssumptions(BaseModel):
    """Sampling and price policy used by the reported calculations."""

    annualization_factor: float = Field(
        default=252.0,
        gt=0,
        allow_inf_nan=False,
        description="Return observations per year; use 365 for a calendar-day series",
    )
    annualization_basis: str = Field(
        default="equally spaced retained return observations", description="Time basis for annualized quantities"
    )
    cleaning_policy: str = Field(
        default="drop all-missing dates; forward-fill interior gaps; drop incomplete leading history",
        description="No calendar resampling; retained provider observation dates define returns",
    )
    adjusted_prices: bool = Field(default=True, description="Provider prices include corporate-action adjustments")
    rebalancing: str = Field(
        default="constant target weights at each retained observation",
        description="Portfolio weights do not drift as in buy-and-hold",
    )


class ObservationSummary(BaseModel):
    input_observations: int = Field(ge=0)
    used_observations: int = Field(ge=0)
    dropped_observations: int = Field(ge=0)
    filled_values: int = Field(ge=0)
    first_observation: str
    last_observation: str


class ResearchResult(BaseModel):
    assumptions: CalculationAssumptions = Field(default_factory=CalculationAssumptions)
    observations: ObservationSummary | None = Field(
        default=None, description="Actual input coverage and cleaning; absent on manually constructed legacy results"
    )


class PortfolioRiskMetrics(ResearchResult):
    """Comprehensive portfolio performance and risk decomposition metrics."""

    model_config = ConfigDict(populate_by_name=True)

    tickers: list[str] = Field(..., description="List of asset tickers in portfolio")
    weights: list[float] = Field(..., description="Normalized portfolio asset weights")
    benchmark: str = Field("SPY", description="Benchmark ticker used for Beta and Alpha")
    period: str = Field("1y", description="Historical lookback period")
    annualized_return_percent: float = Field(..., description="Geometrically annualized compound return (%)")
    annualized_volatility_percent: float = Field(..., description="Annualized standard deviation / volatility (%)")
    sharpe_ratio: float | None = Field(None, description="Sharpe ratio when volatility is non-zero")
    sortino_ratio: float | None = Field(None, description="Sortino ratio when downside deviation is non-zero")
    calmar_ratio: float | None = Field(None, description="Calmar ratio when maximum drawdown is non-zero")
    max_drawdown_percent: float = Field(..., description="Maximum peak-to-trough decline (%)")
    var_95_percent: float = Field(
        ...,
        description="Signed return per retained observation at the linearly interpolated 5th percentile (%); losses are negative",
    )
    var_99_percent: float = Field(
        ...,
        description="Signed return per retained observation at the linearly interpolated 1st percentile (%); losses are negative",
    )
    cvar_95_percent: float = Field(
        ...,
        description="Mean signed return per retained observation over exactly the worst 5% empirical probability mass (%); losses are negative",
    )
    cvar_99_percent: float = Field(
        ...,
        description="Mean signed return per retained observation over exactly the worst 1% empirical probability mass (%); losses are negative",
    )
    beta: float | None = Field(None, description="Sensitivity / Beta relative to benchmark when estimable")
    alpha_percent: float | None = Field(
        None, description="Arithmetic annualization of the periodic excess-return regression intercept (%)"
    )
    r_squared: float | None = Field(None, description="R-Squared correlation coefficient when estimable")


class CorrelationMatrixResult(ResearchResult):
    """Pairwise correlation and covariance matrices across multi-asset baskets."""

    model_config = ConfigDict(populate_by_name=True)

    assets: list[str] = Field(..., description="Ordered list of asset tickers")
    period: str = Field("1y", description="Historical lookback period")
    correlation_matrix: dict[str, dict[str, float]] = Field(
        ..., description="Pairwise Pearson correlation matrix (-1.0 to +1.0)"
    )
    annualized_covariance_matrix: dict[str, dict[str, float]] = Field(..., description="Annualized covariance matrix")


class AssetAllocationWeight(BaseModel):
    """Target weight and risk metrics for a single asset in an allocation model."""

    model_config = ConfigDict(populate_by_name=True)

    ticker: str = Field(..., description="Asset ticker symbol")
    weight_percent: float = Field(..., description="Target portfolio allocation weight (%)")
    annualized_volatility_percent: float = Field(..., description="Asset historical annualized volatility (%)")
    risk_contribution_percent: float | None = Field(
        ..., description="Relative covariance-based risk contribution (%); null for numerically zero portfolio variance"
    )


class PortfolioAllocationResult(ResearchResult):
    """Optimal asset allocation portfolio weights."""

    model_config = ConfigDict(populate_by_name=True)

    strategy: str = Field(..., description="Asset allocation strategy name (e.g. Risk Parity, Minimum Variance)")
    period: str = Field("1y", description="Historical lookback period used for optimization")
    allocations: list[AssetAllocationWeight] = Field(..., description="List of optimal asset weights")


class RollingMetricPoint(BaseModel):
    """A single historical observation point in a rolling metric timeseries."""

    model_config = ConfigDict(populate_by_name=True)

    date: str = Field(..., description="Date string (YYYY-MM-DD)")
    beta: float = Field(..., description="Rolling beta value")


class RollingBetaSeries(ResearchResult):
    """Historical rolling window Beta sensitivity series against a benchmark."""

    model_config = ConfigDict(populate_by_name=True)

    ticker: str = Field(..., description="Asset ticker symbol")
    benchmark: str = Field("SPY", description="Benchmark ticker symbol")
    window: int = Field(60, description="Rolling calculation window in trading days")
    current_beta: float | None = Field(None, description="Most recent rolling beta value when estimable")
    data_points: list[RollingMetricPoint] = Field(default_factory=list, description="Historical rolling beta points")


class DrawdownPoint(BaseModel):
    """A single underwater drawdown point."""

    model_config = ConfigDict(populate_by_name=True)

    date: str = Field(..., description="Date string (YYYY-MM-DD)")
    drawdown_percent: float = Field(..., description="Percentage decline from historical peak (%)")
    high_water_mark: float = Field(..., description="Cumulative peak high water mark")


class DrawdownSeriesResult(ResearchResult):
    """Historical underwater drawdown curve and recovery statistics."""

    model_config = ConfigDict(populate_by_name=True)

    portfolio: list[str] = Field(..., description="Portfolio tickers")
    max_drawdown_percent: float = Field(..., description="Maximum historical peak-to-trough drawdown (%)")
    peak_date: str | None = Field(None, description="Date of the peak before maximum drawdown")
    trough_date: str | None = Field(None, description="Date of the trough of maximum drawdown")
    data_points: list[DrawdownPoint] = Field(default_factory=list, description="Historical drawdown curve points")


class BacktestTrade(BaseModel):
    """A single closed trade record generated during a strategy backtest."""

    model_config = ConfigDict(populate_by_name=True)

    entry_date: str = Field(..., description="Position entry date")
    exit_date: str = Field(..., description="Position exit date")
    entry_price: float = Field(..., description="Execution entry price")
    exit_price: float = Field(..., description="Execution exit price")
    return_percent: float = Field(..., description="Net percentage trade return after execution slippage (%)")
    gross_return_percent: float | None = Field(
        None, description="Price-only trade return before execution slippage (%)"
    )
    profit_loss: float = Field(..., description="Dollar profit or loss")


class EquityPoint(BaseModel):
    """An equity curve observation point."""

    model_config = ConfigDict(populate_by_name=True)

    date: str = Field(..., description="Date string")
    equity: float = Field(..., description="Account equity balance ($)")


class BacktestResult(ResearchResult):
    """Comprehensive performance report from a rule-based quantitative strategy backtest."""

    model_config = ConfigDict(populate_by_name=True)

    ticker: str = Field(..., description="Tested asset ticker")
    strategy_name: str = Field(..., description="Strategy name and parameters")
    period: str = Field("5y", description="Backtest lookback period")
    evaluation_start: str = Field(..., description="First observation of the shared strategy and benchmark evaluation")
    evaluation_end: str = Field(..., description="Last observation of the shared strategy and benchmark evaluation")
    warmup_observations: int = Field(
        ...,
        ge=0,
        description="Initial price observations before the first possible execution; strategy holds zero-yield cash",
    )
    initial_capital: float = Field(10000.0, description="Starting cash capital")
    ending_capital: float = Field(..., description="Final equity capital")
    total_return_percent: float = Field(..., description="Cumulative strategy return (%)")
    cagr_percent: float = Field(..., description="Compound Annual Growth Rate (%)")
    buy_and_hold_return_percent: float = Field(
        ...,
        description="Gross buy-and-hold return over the full shared evaluation period, including strategy warmup (%)",
    )
    win_rate_percent: float = Field(..., description="Percentage of winning closed trades (%)")
    profit_factor: float | None = Field(None, description="Net profitable trade P/L divided by net losing trade P/L")
    total_trades: int = Field(..., description="Total round-trip trades executed")
    max_drawdown_percent: float = Field(..., description="Strategy maximum drawdown (%)")
    trades: list[BacktestTrade] = Field(default_factory=list, description="Sample of executed trades")
    equity_curve: list[EquityPoint] = Field(default_factory=list, description="Sampled historical equity curve")


class FactorLoading(BaseModel):
    """Dimensionless raw-return loading for one explanatory asset."""

    factor: str = Field(description="Explanatory asset identifier")
    beta: float = Field(description="OLS return coefficient")
    t_statistic: float | None = Field(default=None, description="Newey-West t-statistic when estimable")


class FactorExposuresResult(ResearchResult):
    """Raw-return ETF regression with separate intercept and goodness of fit."""

    ticker: str = Field(description="Analyzed asset")
    period: str = Field(default="2y", description="Historical lookback period")
    annualized_intercept_percent: float = Field(description="Annualized raw-return intercept (%); not Jensen alpha")
    intercept_t_statistic: float | None = Field(default=None, description="Newey-West intercept t-statistic")
    r_squared: float = Field(description="Model goodness of fit, dimensionless")
    loadings: list[FactorLoading] = Field(default_factory=list, description="Dimensionless explanatory asset loadings")
