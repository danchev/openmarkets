"""Core vectorized quantitative portfolio risk mathematics and strategy backtesting engines."""

import warnings
from dataclasses import dataclass
from typing import Any, TypedDict, cast

import numpy as np
import pandas as pd

from openmarkets.core.indicators import rsi as calculate_rsi


@dataclass(frozen=True)
class PreparedPriceHistory:
    """Prices and the evidence needed to interpret their cleaning policy."""

    prices: pd.DataFrame
    input_observations: int
    dropped_observations: int
    filled_values: int

    def summary(self) -> dict[str, Any]:
        return {
            "input_observations": self.input_observations,
            "used_observations": len(self.prices),
            "dropped_observations": self.dropped_observations,
            "filled_values": self.filled_values,
            "first_observation": str(self.prices.index[0]),
            "last_observation": str(self.prices.index[-1]),
        }


def _validate_observation_index(index: pd.Index) -> None:
    """Require an unambiguous chronological observation sequence."""
    if not index.is_unique or not index.is_monotonic_increasing:
        raise ValueError("Observation index must be unique and increasing")


def prepare_price_history(price_df: pd.DataFrame, *, minimum_observations: int = 3) -> PreparedPriceHistory:
    """Validate a price matrix and retain only complete, finite observations."""
    if not isinstance(price_df, pd.DataFrame) or price_df.columns.empty:
        raise ValueError("At least one asset price column is required")
    _validate_observation_index(price_df.index)
    if not price_df.columns.is_unique:
        raise ValueError("Asset price columns must be unique")
    finite_df = price_df.replace([np.inf, -np.inf], np.nan).dropna(how="all")
    clean_df = finite_df.ffill()
    filled_mask = finite_df.isna() & clean_df.notna()
    incomplete_rows = clean_df.isna().any(axis=1)
    dropped_rows = int(incomplete_rows.sum())
    if dropped_rows:
        warnings.warn(
            f"Dropped {dropped_rows} of {len(clean_df)} price observations ({dropped_rows / len(clean_df):.1%}) "
            "because one or more assets lacked an initial price; portfolio calculations use the remaining "
            "common history.",
            RuntimeWarning,
            stacklevel=2,
        )
    clean_df = clean_df.dropna()
    filled_values = int(filled_mask.loc[clean_df.index].to_numpy().sum())
    if len(clean_df) < minimum_observations:
        raise ValueError(f"At least {minimum_observations} complete price observations are required")
    if (clean_df <= 0).any().any():
        raise ValueError("Asset prices must be positive")
    return PreparedPriceHistory(clean_df, len(price_df), len(price_df) - len(clean_df), filled_values)


def _validate_returns(returns: pd.Series, *, minimum_observations: int = 2) -> pd.Series:
    _validate_observation_index(returns.index)
    clean = returns.replace([np.inf, -np.inf], np.nan).dropna().astype(float)
    if len(clean) < minimum_observations:
        raise ValueError(f"At least {minimum_observations} finite return observations are required")
    if (clean < -1).any():
        raise ValueError("Returns must be at least -100%")
    return clean


def _portfolio_risk_contributions(covariance: np.ndarray, weights: np.ndarray) -> np.ndarray | None:
    """Return relative contributions, or None for numerically zero variance."""
    portfolio_variance = float(weights @ covariance @ weights)
    # A scale-relative roundoff bound avoids treating low-volatility assets as
    # zero risk merely because their variance is small in absolute units.
    tolerance = 8 * np.finfo(float).eps * len(weights) * float(np.max(np.abs(covariance)))
    if not np.isfinite(portfolio_variance) or portfolio_variance < -tolerance:
        raise ValueError("Portfolio variance must be finite and non-negative")
    if portfolio_variance <= tolerance:
        return None
    return weights * (covariance @ weights) / portfolio_variance * 100


def _project_to_simplex(values: np.ndarray) -> np.ndarray:
    """Euclidean projection onto non-negative weights summing to one."""
    sorted_values = np.sort(values)[::-1]
    cumulative = np.cumsum(sorted_values) - 1
    indices = np.arange(1, len(values) + 1)
    eligible = sorted_values - cumulative / indices > 0
    rho = int(indices[eligible][-1])
    threshold = cumulative[rho - 1] / rho
    return np.maximum(values - threshold, 0)


def _elapsed_years(index: pd.Index, annualization_factor: float = 252.0) -> float:
    """Calculate elapsed years from dates, falling back to trading observations."""
    if not np.isfinite(annualization_factor) or annualization_factor <= 0:
        raise ValueError("annualization_factor must be finite and positive")
    if isinstance(index, pd.DatetimeIndex) and len(index) > 1:
        first, last = cast(pd.Timestamp, index[0]), cast(pd.Timestamp, index[-1])
        elapsed_days = (last.to_pydatetime() - first.to_pydatetime()).total_seconds() / 86_400
        if elapsed_days > 0:
            return elapsed_days / 365.25
    return max((len(index) - 1) / annualization_factor, 1 / annualization_factor)


def _closed_trade_records(
    prices: pd.Series,
    signal: pd.Series,
    equity: pd.Series,
    execution_costs: pd.Series,
) -> list[dict[str, Any]]:
    """Create net round-trip records, liquidating an open position at the final close."""
    trades: list[dict[str, Any]] = []
    entry_date: str | None = None
    entry_price = 0.0
    entry_equity = 0.0
    position_changes = signal.diff().fillna(signal)

    for offset, (_, change) in enumerate(position_changes.items()):
        execution_offset = offset
        execution_date = str(prices.index[execution_offset]).split(" ")[0]
        execution_price = float(prices.iloc[execution_offset])
        execution_equity = float(equity.iloc[execution_offset])
        execution_cost = float(execution_costs.iloc[execution_offset])
        if change == 1 and entry_date is None:
            entry_date = execution_date
            entry_price = execution_price
            # Entry execution cost is already reflected in equity. Recover
            # the capital immediately before entry for net round-trip P/L.
            entry_equity = execution_equity / (1.0 - execution_cost)
        elif change == -1 and entry_date is not None:
            net_pnl = execution_equity - entry_equity
            trades.append(
                {
                    "entry_date": entry_date,
                    "exit_date": execution_date,
                    "entry_price": round(entry_price, 2),
                    "exit_price": round(execution_price, 2),
                    "return_percent": round(net_pnl / entry_equity * 100, 2),
                    "gross_return_percent": round((execution_price / entry_price - 1) * 100, 2),
                    "profit_loss": round(net_pnl, 2),
                }
            )
            entry_date = None

    if entry_date is not None:
        exit_price = float(prices.iloc[-1])
        exit_equity = float(equity.iloc[-1])
        net_pnl = exit_equity - entry_equity
        trades.append(
            {
                "entry_date": entry_date,
                "exit_date": str(prices.index[-1]).split(" ")[0],
                "entry_price": round(entry_price, 2),
                "exit_price": round(exit_price, 2),
                "return_percent": round(net_pnl / entry_equity * 100, 2),
                "gross_return_percent": round((exit_price / entry_price - 1) * 100, 2),
                "profit_loss": round(net_pnl, 2),
            }
        )
    return trades


def _execution_costs(raw_signal: pd.Series, slippage_bps: float) -> pd.Series:
    """Return effective close-equity cost fractions for binary long/cash positions.

    Each entry or exit retains ``1 - slippage_bps / 10000`` of equity.
    Compound both charges if entry and terminal liquidation share a close.
    """
    turnover = raw_signal.diff().abs().fillna(raw_signal.abs())
    # Open positions are liquidated at the final close for trade reporting.
    turnover.iloc[-1] += abs(raw_signal.iloc[-1])
    return cast(pd.Series, 1.0 - (1.0 - slippage_bps / 10_000.0) ** turnover)


def _sample_equity_curve(equity: pd.Series) -> list[dict[str, Any]]:
    sampled = equity.iloc[:: max(1, len(equity) // 30)]
    if sampled.index[-1] != equity.index[-1]:
        sampled = pd.concat([sampled, equity.iloc[[-1]]])
    return [
        {"date": str(timestamp).split(" ")[0], "equity": round(float(cast(float, value)), 2)}
        for timestamp, value in sampled.items()
    ]


def _backtest_evaluation(prices: pd.Series, warmup_observations: int) -> dict[str, Any]:
    """Describe the full-history evaluation shared by strategy and benchmark."""
    return {
        "evaluation_start": str(prices.index[0]).split(" ")[0],
        "evaluation_end": str(prices.index[-1]).split(" ")[0],
        "warmup_observations": warmup_observations,
        "buy_and_hold_return_percent": round(float(prices.iloc[-1] / prices.iloc[0] - 1) * 100, 2),
    }


def compute_portfolio_returns(
    price_df: pd.DataFrame, weights: list[float] | None = None
) -> tuple[pd.Series, list[float]]:
    """Compute weighted portfolio daily return series from historical price DataFrame.

    Assumes frictionless daily rebalancing to constant target weights over the
    assets' common history. Weights do not drift as in a buy-and-hold portfolio.

    Args:
        price_df: DataFrame of asset close prices indexed by timestamp/date.
        weights: Optional list of portfolio weights summing to 1.0. Defaults to equal-weight.

    Returns:
        Tuple of (portfolio_returns_series, normalized_weights_list).
    """
    clean_df = prepare_price_history(price_df).prices
    daily_returns = clean_df.pct_change().dropna()

    num_assets = len(clean_df.columns)
    if weights is None:
        norm_weights = [1.0 / num_assets] * num_assets
    else:
        if len(weights) != num_assets:
            raise ValueError(f"weights must contain exactly {num_assets} values")
        if not all(np.isfinite(weight) and weight >= 0 for weight in weights):
            raise ValueError("weights must contain only finite, non-negative values")
        total_w = sum(weights)
        if total_w <= 0:
            raise ValueError("weights must sum to a positive value")
        norm_weights = [w / total_w for w in weights]

    w_arr = np.array(norm_weights)
    port_returns = cast(pd.Series, daily_returns.dot(w_arr))
    return port_returns, norm_weights


def _drawdown_components(returns: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return wealth, high-water marks and drawdowns without display rounding."""
    cum_ret = (1 + returns).cumprod()
    # Initial capital is the first high-water mark. Without this floor, a loss
    # in the first return observation is treated as the starting peak and is
    # omitted from both drawdown and Calmar ratio calculations.
    high_water = cum_ret.cummax().clip(lower=1.0)
    dd_series = (cum_ret - high_water) / high_water
    return cum_ret, high_water, dd_series


def compute_drawdown_curve(returns: pd.Series) -> tuple[list[dict[str, Any]], float, str | None, str | None]:
    """Compute underwater drawdown timeseries, max drawdown, and peak/trough dates."""
    if returns.empty:
        return [], 0.0, None, None
    returns = _validate_returns(returns, minimum_observations=1)
    cum_ret, high_water, dd_series = _drawdown_components(returns)

    max_dd = float(dd_series.min())

    # Find trough date and peak date for max drawdown
    trough_index = dd_series.idxmin() if not dd_series.empty and max_dd < 0 else None
    trough_date = str(trough_index).split(" ")[0] if trough_index is not None else None
    peak_date = None
    if trough_index is not None:
        sub_cum = cum_ret.loc[:trough_index]
        peak_value = float(high_water.loc[trough_index])
        # The running maximum is an actual wealth observation. A loose
        # isclose tolerance can incorrectly label a small-loss trough a peak.
        prior_peaks = sub_cum[sub_cum == peak_value]
        if not prior_peaks.empty:
            peak_date = str(prior_peaks.index[-1]).split(" ")[0]

    points: list[dict[str, Any]] = []
    for dt, val in dd_series.items():
        dt_str = str(dt).split(" ")[0]
        points.append(
            {
                "date": dt_str,
                "drawdown_percent": round(float(val) * 100, 2),
                "high_water_mark": round(float(high_water.loc[dt]), 4),
            }
        )

    return points, round(max_dd * 100, 2), peak_date, trough_date


def _empirical_expected_shortfall(sorted_returns: np.ndarray, tail_probability: float) -> float:
    """Integrate the empirical lower quantile; inputs are sorted finite returns.

    Signed return convention (negative for losses). Acerbi–Tasche (2002),
    Definition 2.6 / equation (3.3): https://arxiv.org/abs/cond-mat/0104295.
    """
    tail_mass = len(sorted_returns) * tail_probability
    whole = int(np.floor(tail_mass))
    fractional = tail_mass - whole
    tail_sum = float(sorted_returns[:whole].sum())
    if fractional > 0:
        tail_sum += fractional * float(sorted_returns[whole])
    return tail_sum / tail_mass


def compute_risk_metrics(
    returns: pd.Series,
    benchmark_returns: pd.Series | None = None,
    risk_free_rate: float = 0.045,
    annualization_factor: float = 252.0,
) -> dict[str, Any]:
    """Compute comprehensive quantitative portfolio risk and performance metrics.

    Args:
        returns: Portfolio daily returns Series.
        benchmark_returns: Benchmark daily returns Series (e.g. SPY).
        risk_free_rate: Effective annual risk-free rate, greater than -100%.
        annualization_factor: Number of equally spaced return observations per year.

    VaR uses linearly interpolated return percentiles; ES integrates the
    empirical return quantile over exactly 5%/1% probability mass. Both use
    signed returns, so losses are negative. Square-root volatility/Sharpe
    scaling assumes uncorrelated period returns; cash target returns are constant.

    Returns:
        Dictionary of Sharpe, Sortino, Calmar, Volatility, VaR, CVaR, Beta, and Alpha.
    """
    if not np.isfinite(risk_free_rate) or risk_free_rate <= -1:
        raise ValueError("risk_free_rate must be finite and greater than -1")
    if not np.isfinite(annualization_factor) or annualization_factor <= 0:
        raise ValueError("annualization_factor must be finite and positive")
    returns = _validate_returns(returns)
    if len(returns) < 100:
        warnings.warn(
            "VaR and CVaR are being estimated from fewer than 100 return observations; "
            "historical tail estimates may be unstable.",
            RuntimeWarning,
            stacklevel=2,
        )

    cumulative_growth = float((1 + returns).prod())
    ann_ret = cumulative_growth ** (annualization_factor / len(returns)) - 1
    # Subtracting a rounded sample mean can leave spurious ~epsilon variance
    # even for an exactly constant series. Such a series has undefined Sharpe.
    periodic_vol = 0.0 if returns.nunique() == 1 else float(cast(float, returns.std()))
    ann_vol = float(periodic_vol * np.sqrt(annualization_factor))

    # Sharpe and Sortino use arithmetic excess returns. The annual risk-free
    # rate is converted to the same per-observation basis as the return series.
    periodic_risk_free = float(np.expm1(np.log1p(risk_free_rate) / annualization_factor))
    excess_returns = returns - periodic_risk_free
    excess_mean = float(excess_returns.mean())
    excess_vol = ann_vol  # Subtracting a constant risk-free return preserves variance.
    sharpe = (excess_mean * annualization_factor / excess_vol) if excess_vol > 0 else None

    # Full-sample lower partial moment: above-target observations contribute zero.
    downside_deviation = float(np.sqrt((np.minimum(excess_returns, 0) ** 2).mean()) * np.sqrt(annualization_factor))
    sortino = (excess_mean * annualization_factor / downside_deviation) if downside_deviation > 0 else None

    # Max Drawdown & Calmar Ratio
    _, _, drawdowns = _drawdown_components(returns)
    abs_dd = abs(float(drawdowns.min()))
    max_dd_pct = round(-abs_dd * 100, 2)
    calmar = (ann_ret / abs_dd) if abs_dd > 0 else None

    # Value-at-Risk (Historical VaR)
    var_95 = float(np.percentile(returns, 5))
    var_99 = float(np.percentile(returns, 1))

    # Exact empirical ES includes only the required probability mass at ties
    # and a fractional boundary observation when n * tail_probability is not integer.
    sorted_returns = np.sort(returns.to_numpy())
    cvar_95 = _empirical_expected_shortfall(sorted_returns, 0.05)
    cvar_99 = _empirical_expected_shortfall(sorted_returns, 0.01)

    # Beta and Alpha vs Benchmark
    beta = None
    alpha = None
    r_squared = None

    if benchmark_returns is not None and not benchmark_returns.empty:
        _validate_observation_index(benchmark_returns.index)
        clean_benchmark = benchmark_returns.replace([np.inf, -np.inf], np.nan)
        aligned = pd.concat([returns, clean_benchmark], axis=1).dropna()
        if len(aligned) > 5:
            p_ret = aligned.iloc[:, 0]
            b_ret = aligned.iloc[:, 1]
            if (b_ret < -1).any():
                raise ValueError("Benchmark returns must be at least -100%")
            cov = p_ret.cov(b_ret)
            b_var = b_ret.var()
            if np.isfinite(b_var) and b_var > np.finfo(float).eps:
                beta = float(cov / b_var)
                # Beta is estimated from arithmetic periodic returns, so CAPM
                # alpha must use arithmetic annualized returns as well. Using
                # geometric returns here would mix volatility drag into alpha.
                alpha = float(
                    ((p_ret - periodic_risk_free).mean() - beta * (b_ret - periodic_risk_free).mean())
                    * annualization_factor
                )
                p_var = p_ret.var()
                if np.isfinite(p_var) and p_var > np.finfo(float).eps:
                    corr = np.corrcoef(p_ret, b_ret)[0, 1]
                    if np.isfinite(corr):
                        r_squared = float(corr**2)

    return {
        "annualized_return_percent": round(ann_ret * 100, 2),
        "annualized_volatility_percent": round(ann_vol * 100, 2),
        "sharpe_ratio": round(sharpe, 3) if sharpe is not None else None,
        "sortino_ratio": round(sortino, 3) if sortino is not None else None,
        "calmar_ratio": round(calmar, 3) if calmar is not None else None,
        "max_drawdown_percent": max_dd_pct,
        "var_95_percent": round(var_95 * 100, 2),
        "var_99_percent": round(var_99 * 100, 2),
        "cvar_95_percent": round(cvar_95 * 100, 2),
        "cvar_99_percent": round(cvar_99 * 100, 2),
        "beta": round(beta, 3) if beta is not None else None,
        "alpha_percent": round(alpha * 100, 2) if alpha is not None else None,
        "r_squared": round(r_squared, 3) if r_squared is not None else None,
    }


def compute_correlation_and_covariance(
    price_df: pd.DataFrame,
    annualization_factor: float = 252.0,
) -> tuple[list[str], dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Compute pairwise correlation matrix and annualized covariance matrix across asset returns."""
    if not np.isfinite(annualization_factor) or annualization_factor <= 0:
        raise ValueError("annualization_factor must be finite and positive")
    clean_df = prepare_price_history(price_df).prices
    returns = clean_df.pct_change().dropna()
    assets = list(clean_df.columns)

    corr_df = returns.corr()
    cov_df = returns.cov() * annualization_factor
    if not np.isfinite(corr_df.to_numpy()).all() or not np.isfinite(cov_df.to_numpy()).all():
        raise ValueError("Correlation requires at least two assets with non-zero return variance")

    corr_dict: dict[str, dict[str, float]] = {}
    cov_dict: dict[str, dict[str, float]] = {}

    for a1 in assets:
        corr_dict[a1] = {}
        cov_dict[a1] = {}
        for a2 in assets:
            corr_dict[a1][a2] = round(float(corr_df.loc[a1, a2]), 4)
            cov_dict[a1][a2] = round(float(cov_df.loc[a1, a2]), 4)

    return assets, corr_dict, cov_dict


def compute_risk_parity_weights(price_df: pd.DataFrame, annualization_factor: float = 252.0) -> list[dict[str, Any]]:
    """Compute long-only equal-risk-contribution (risk parity) weights.

    The convex risk-budgeting system is solved with cyclic coordinate descent,
    avoiding a heavyweight optimization dependency while accounting for the full
    covariance matrix rather than using inverse volatility as a proxy.
    """
    if not np.isfinite(annualization_factor) or annualization_factor <= 0:
        raise ValueError("annualization_factor must be finite and positive")
    clean_df = prepare_price_history(price_df).prices
    returns = clean_df.pct_change().dropna()
    vols = returns.std() * np.sqrt(annualization_factor)

    if not np.isfinite(vols.to_numpy()).all() or (vols <= 0).any():
        raise ValueError("Risk parity allocation requires positive finite asset volatility")
    covariance = returns.cov().to_numpy() * annualization_factor
    if not np.isfinite(covariance).all():
        raise ValueError("Risk parity covariance matrix contains non-finite values")

    num_assets = covariance.shape[0]
    diagonal_scale = float(np.trace(covariance) / num_assets)
    ridge = max(diagonal_scale * 1e-10, np.finfo(float).eps)
    regularized_covariance = covariance + np.eye(num_assets) * ridge
    budgets = np.full(num_assets, 1.0 / num_assets)
    solution = np.ones(num_assets)

    for _ in range(10_000):
        previous = solution.copy()
        for index in range(num_assets):
            variance = float(regularized_covariance[index, index])
            marginal_without_self = float(regularized_covariance[index] @ solution - variance * solution[index])
            discriminant = marginal_without_self**2 + 4.0 * variance * budgets[index]
            solution[index] = (-marginal_without_self + np.sqrt(discriminant)) / (2.0 * variance)
        if np.linalg.norm(solution - previous, ord=np.inf) < 1e-12:
            break
    else:
        raise ValueError("Risk parity optimization did not converge")

    weights = solution / solution.sum()
    contributions = _portfolio_risk_contributions(covariance, weights)
    if contributions is None:
        raise ValueError("Risk parity requires positive, numerically attributable portfolio variance")
    res: list[dict[str, Any]] = []
    for index, ticker in enumerate(clean_df.columns):
        w = float(weights[index])
        v = float(vols[ticker])
        res.append(
            {
                "ticker": ticker,
                "weight_percent": round(w * 100, 2),
                "annualized_volatility_percent": round(v * 100, 2),
                "risk_contribution_percent": round(float(contributions[index]), 2),
            }
        )
    return res


def compute_minimum_variance_weights(
    price_df: pd.DataFrame, annualization_factor: float = 252.0
) -> list[dict[str, Any]]:
    """Compute numerical Minimum Variance portfolio weights with simplex projection.

    Constrained to long-only non-negative weights.
    """
    if not np.isfinite(annualization_factor) or annualization_factor <= 0:
        raise ValueError("annualization_factor must be finite and positive")
    clean_df = prepare_price_history(price_df).prices
    returns = clean_df.pct_change().dropna()
    cov = returns.cov().values * annualization_factor

    if not np.isfinite(cov).all():
        raise ValueError("Covariance matrix contains non-finite values")

    # Projected-gradient solution of the long-only constrained problem. The
    # sample covariance is positive semidefinite, so no ridge is needed to
    # define this convex objective; adding one would solve a different problem.
    num_assets = cov.shape[0]
    largest_eigenvalue = float(np.linalg.eigvalsh(cov).max())
    if not np.isfinite(largest_eigenvalue) or largest_eigenvalue < 0:
        raise ValueError("Covariance matrix must have non-negative maximum eigenvalue")
    # Scale to a unit spectral norm: the gradient has Lipschitz constant 2.
    # FISTA acceleration helps with highly correlated assets without changing
    # the objective by adding a covariance ridge.
    # All-zero covariance: every feasible portfolio is optimal. The equal-weight
    # initialization below provides a deterministic tie-break without a ridge.
    scaled_cov = cov / largest_eigenvalue if largest_eigenvalue > 0 else cov
    norm_weights = np.ones(num_assets) / num_assets
    extrapolated = norm_weights.copy()
    momentum = 1.0
    for _ in range(10_000):
        candidate = _project_to_simplex(extrapolated - scaled_cov @ extrapolated)
        gradient = 2.0 * scaled_cov @ candidate
        # Convexity bounds objective suboptimality by the simplex dual gap.
        # Small changes in weights alone can falsely indicate convergence.
        # In original variance units, this tolerance is 1e-10 * lambda_max.
        dual_gap = float(gradient @ candidate - gradient.min())
        if dual_gap <= 1e-10:
            norm_weights = candidate
            break
        next_momentum = (1.0 + np.sqrt(1.0 + 4.0 * momentum**2)) / 2.0
        extrapolated = candidate + ((momentum - 1.0) / next_momentum) * (candidate - norm_weights)
        norm_weights = candidate
        momentum = next_momentum
    else:
        raise ValueError("Minimum variance optimization did not converge")

    vols = returns.std() * np.sqrt(annualization_factor)
    contributions = _portfolio_risk_contributions(cov, norm_weights)
    res: list[dict[str, Any]] = []
    for i, ticker in enumerate(clean_df.columns):
        w = float(norm_weights[i])
        v = float(vols[ticker])
        res.append(
            {
                "ticker": ticker,
                "weight_percent": round(w * 100, 2),
                "annualized_volatility_percent": round(v * 100, 2),
                "risk_contribution_percent": round(float(contributions[i]), 2) if contributions is not None else None,
            }
        )
    return res


def compute_rolling_beta(
    asset_returns: pd.Series, benchmark_returns: pd.Series, window: int = 60
) -> list[dict[str, Any]]:
    """Compute rolling window Beta timeseries of an asset against a benchmark."""
    if window < 2:
        raise ValueError("window must be at least 2")
    _validate_observation_index(asset_returns.index)
    _validate_observation_index(benchmark_returns.index)
    aligned = pd.concat([asset_returns, benchmark_returns], axis=1).dropna()
    if len(aligned) < window:
        return []

    p_ret = aligned.iloc[:, 0]
    b_ret = aligned.iloc[:, 1]

    cov = p_ret.rolling(window=window).cov(b_ret)
    b_var = b_ret.rolling(window=window).var()
    rolling_beta = (cov / b_var.replace(0, np.nan)).replace([np.inf, -np.inf], np.nan)

    points: list[dict[str, Any]] = []
    for dt, val in rolling_beta.dropna().items():
        dt_str = str(dt).split(" ")[0]
        points.append({"date": dt_str, "beta": round(float(val), 3)})
    return points


def _evaluate_strategy(
    clean_p: pd.Series,
    raw_signal: pd.Series,
    *,
    warmup_observations: int,
    initial_capital: float,
    slippage_bps: float,
    strategy_name: str,
) -> dict[str, Any]:
    """Execute next-close signals, costs, liquidation, and net performance once.

    Signal generation is strategy-specific; execution timing, accounting and
    report sampling are shared policy and must not drift between strategies.
    """
    execution_signal = cast(pd.Series, raw_signal.shift(1).fillna(0))
    signal = cast(pd.Series, execution_signal.shift(1).fillna(0))
    asset_ret = clean_p.pct_change().fillna(0)
    execution_cost = _execution_costs(execution_signal, slippage_bps)
    strat_ret = cast(pd.Series, (1.0 + signal * asset_ret) * (1.0 - execution_cost) - 1.0)

    equity = initial_capital * (1 + strat_ret).cumprod()

    total_strat_ret = float((equity.iloc[-1] - initial_capital) / initial_capital)

    years = _elapsed_years(clean_p.index)
    cagr = float((equity.iloc[-1] / initial_capital) ** (1.0 / years) - 1.0)

    trades = _closed_trade_records(clean_p, execution_signal, equity, execution_cost)

    winning_trades = [t for t in trades if t["profit_loss"] > 0]
    losing_trades = [t for t in trades if t["profit_loss"] <= 0]
    win_rate = (len(winning_trades) / len(trades) * 100) if trades else 0.0

    gross_profit = sum(t["profit_loss"] for t in winning_trades)
    gross_loss = abs(sum(t["profit_loss"] for t in losing_trades))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else None

    _, max_dd_pct, _, _ = compute_drawdown_curve(strat_ret)

    eq_points = _sample_equity_curve(equity)

    return {
        "strategy_name": strategy_name,
        "ending_capital": round(float(equity.iloc[-1]), 2),
        "total_return_percent": round(total_strat_ret * 100, 2),
        "cagr_percent": round(cagr * 100, 2),
        **_backtest_evaluation(clean_p, warmup_observations),
        "win_rate_percent": round(win_rate, 2),
        "profit_factor": round(profit_factor, 2) if profit_factor is not None else None,
        "total_trades": len(trades),
        "max_drawdown_percent": max_dd_pct,
        "trades": trades[-10:],
        "equity_curve": eq_points,
    }


def run_moving_average_crossover(
    prices: pd.Series,
    fast_window: int = 50,
    slow_window: int = 200,
    initial_capital: float = 10000.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """Backtest a moving-average trend strategy.

    Targets long when the fast average exceeds the slow average, including at first eligibility.
    Targets cash during warmup and whenever the fast average is at or below the slow average.
    Signals execute at the next observation's close. ``slippage_bps`` is a
    proportional cost on equity at that close, charged per entry or exit.
    Strategy and gross buy-and-hold use the full input history; the strategy
    earns zero on cash during warmup and while out of position.
    """
    if fast_window < 1 or slow_window <= fast_window:
        raise ValueError("slow_window must be greater than fast_window, and both must be positive")
    if not np.isfinite(initial_capital) or initial_capital <= 0:
        raise ValueError("initial_capital must be a finite positive number")
    if not np.isfinite(slippage_bps) or not 0 <= slippage_bps < 10_000:
        raise ValueError("slippage_bps must be finite, non-negative, and less than 10000")
    _validate_observation_index(prices.index)
    clean_p = prices.replace([np.inf, -np.inf], np.nan).dropna().astype(float)
    if (clean_p <= 0).any():
        raise ValueError("prices must be positive")
    if len(clean_p) <= slow_window:
        raise ValueError(f"At least {slow_window + 1} price observations are required")

    fast_ma = cast(pd.Series, clean_p.rolling(window=fast_window).mean())
    slow_ma = cast(pd.Series, clean_p.rolling(window=slow_window).mean())

    # Signals use close t. Execute them at the next close, then earn the
    # following close-to-close return. This prevents using close t to trade at
    # close t while retaining a close-only data source.
    raw_signal = cast(pd.Series, (fast_ma > slow_ma).astype(int))
    return _evaluate_strategy(
        clean_p,
        raw_signal,
        warmup_observations=slow_window,
        initial_capital=initial_capital,
        slippage_bps=slippage_bps,
        strategy_name=f"SMA Crossover ({fast_window}/{slow_window})",
    )


def _wilder_rsi(prices: pd.Series, window: int) -> pd.Series:
    """Adapt the shared Wilder RSI kernel to a prepared pandas price series."""
    return pd.Series(calculate_rsi(prices.tolist(), window), index=prices.index, name=prices.name, dtype=float)


def run_rsi_mean_reversion(
    prices: pd.Series,
    rsi_window: int = 14,
    oversold: float = 30.0,
    overbought: float = 70.0,
    initial_capital: float = 10000.0,
    slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """Execute RSI Mean-Reversion rule-based backtest.

    Buys when RSI < oversold threshold; exits to cash when RSI > overbought threshold.
    Signals execute at the next observation's close. ``slippage_bps`` is a
    proportional cost on equity at that close, charged per entry or exit.
    Strategy and gross buy-and-hold use the full input history; the strategy
    earns zero on cash during warmup and while out of position.
    """
    if rsi_window < 2:
        raise ValueError("rsi_window must be at least 2")
    if not 0 <= oversold < overbought <= 100:
        raise ValueError("RSI thresholds must satisfy 0 <= oversold < overbought <= 100")
    if not np.isfinite(initial_capital) or initial_capital <= 0:
        raise ValueError("initial_capital must be a finite positive number")
    if not np.isfinite(slippage_bps) or not 0 <= slippage_bps < 10_000:
        raise ValueError("slippage_bps must be finite, non-negative, and less than 10000")
    _validate_observation_index(prices.index)
    clean_p = prices.replace([np.inf, -np.inf], np.nan).dropna().astype(float)
    if (clean_p <= 0).any():
        raise ValueError("prices must be positive")
    if len(clean_p) <= rsi_window + 10:
        raise ValueError(f"At least {rsi_window + 11} price observations are required")

    rsi = _wilder_rsi(clean_p, rsi_window)

    # Generate signals
    in_pos = False
    signals = []
    for val in rsi:
        if pd.isna(val):
            signals.append(0)
        elif not in_pos and val < oversold:
            in_pos = True
            signals.append(1)
        elif in_pos and val > overbought:
            in_pos = False
            signals.append(0)
        else:
            signals.append(1 if in_pos else 0)

    raw_signal = cast(pd.Series, pd.Series(signals, index=clean_p.index))
    return _evaluate_strategy(
        clean_p,
        raw_signal,
        warmup_observations=rsi_window + 1,
        initial_capital=initial_capital,
        slippage_bps=slippage_bps,
        strategy_name=f"RSI Mean-Reversion ({rsi_window} RSI < {oversold} / > {overbought})",
    )


class FactorLoadingEstimate(TypedDict):
    factor: str
    beta: float
    t_statistic: float | None


class FactorRegressionEstimate(TypedDict):
    annualized_intercept_percent: float
    intercept_t_statistic: float | None
    r_squared: float
    loadings: list[FactorLoadingEstimate]


def compute_factor_regressions(
    asset_returns: pd.Series,
    factor_returns_df: pd.DataFrame,
    annualization_factor: float = 252.0,
) -> FactorRegressionEstimate:
    """Compute descriptive raw-return OLS exposures with Newey–West inference.

    The annualized intercept is not Jensen alpha: no risk-free series is
    subtracted and the caller defines the explanatory return columns.
    """
    if not isinstance(factor_returns_df, pd.DataFrame) or factor_returns_df.columns.empty:
        raise ValueError("At least one factor return column is required")
    if not np.isfinite(annualization_factor) or annualization_factor <= 0:
        raise ValueError("annualization_factor must be finite and positive")
    _validate_observation_index(asset_returns.index)
    _validate_observation_index(factor_returns_df.index)
    if not factor_returns_df.columns.is_unique:
        raise ValueError("Factor return columns must be unique")
    aligned = pd.concat([asset_returns, factor_returns_df], axis=1).replace([np.inf, -np.inf], np.nan).dropna()
    if len(aligned) < 20:
        raise ValueError("Factor regression requires at least 20 aligned return observations")

    y = aligned.iloc[:, 0].values
    x_matrix = aligned.iloc[:, 1:].values

    # Add constant intercept for Alpha.
    x_with_const = np.column_stack([np.ones(len(y)), x_matrix])
    parameter_count = x_with_const.shape[1]
    if len(y) <= parameter_count:
        raise ValueError("Factor regression requires more observations than parameters")
    full_rank = np.linalg.matrix_rank(x_with_const) == parameter_count

    beta_coeffs, _, _, _ = np.linalg.lstsq(x_with_const, y, rcond=None)
    alpha = float(beta_coeffs[0] * annualization_factor)

    y_pred = x_with_const.dot(beta_coeffs)
    residuals = y - y_pred
    ss_res = float(np.sum(residuals**2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r_sq = float(1.0 - (ss_res / ss_tot)) if ss_tot > 0 else 0.0

    t_statistics = np.full_like(beta_coeffs, np.nan, dtype=float)
    if full_rank:
        # Newey-West HAC covariance accounts for volatility clustering and short-lag
        # autocorrelation common in financial return series.
        bread = np.linalg.inv(x_with_const.T @ x_with_const)
        scores = x_with_const * residuals[:, np.newaxis]
        meat = scores.T @ scores
        max_lag = min(len(y) - 1, max(1, int(4 * (len(y) / 100) ** (2 / 9))))
        for lag in range(1, max_lag + 1):
            weight = 1.0 - lag / (max_lag + 1)
            autocovariance = scores[lag:].T @ scores[:-lag]
            meat += weight * (autocovariance + autocovariance.T)
        coefficient_covariance = bread @ meat @ bread
        # Small-sample correction for estimating k regression parameters from T
        # observations. The parameter-count check above guarantees T > k.
        coefficient_covariance *= len(y) / (len(y) - parameter_count)
        standard_errors = np.sqrt(np.maximum(np.diag(coefficient_covariance), 0.0))
        t_statistics = np.divide(
            beta_coeffs,
            standard_errors,
            out=t_statistics,
            where=standard_errors > 0,
        )

    loadings: list[FactorLoadingEstimate] = []
    for index, column in enumerate(factor_returns_df.columns):
        statistic = t_statistics[index + 1]
        loadings.append(
            {
                "factor": str(column),
                "beta": round(float(beta_coeffs[index + 1]), 3),
                "t_statistic": round(float(statistic), 3) if np.isfinite(statistic) else None,
            }
        )
    return {
        "annualized_intercept_percent": round(alpha * 100, 2),
        "intercept_t_statistic": round(float(t_statistics[0]), 3) if np.isfinite(t_statistics[0]) else None,
        "r_squared": round(r_sq, 3),
        "loadings": loadings,
    }
