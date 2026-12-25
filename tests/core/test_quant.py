"""Unit tests for core quantitative risk and backtesting mathematics."""

import numpy as np
import pandas as pd
import pytest

from openmarkets.core.quant import (
    _execution_costs,
    _wilder_rsi,
    compute_correlation_and_covariance,
    compute_drawdown_curve,
    compute_factor_regressions,
    compute_minimum_variance_weights,
    compute_portfolio_returns,
    compute_risk_metrics,
    compute_risk_parity_weights,
    compute_rolling_beta,
    run_moving_average_crossover,
    run_rsi_mean_reversion,
)


def _make_sample_prices() -> pd.DataFrame:
    np.random.seed(42)
    dates = pd.date_range("2024-01-01", periods=260, freq="B")
    ret_a = np.random.normal(0.001, 0.015, 260)
    ret_b = np.random.normal(0.0008, 0.012, 260)

    price_a = 100.0 * np.exp(np.cumsum(ret_a))
    price_b = 50.0 * np.exp(np.cumsum(ret_b))
    return pd.DataFrame({"AAPL": price_a, "MSFT": price_b}, index=dates)


def test_compute_portfolio_returns():
    df = _make_sample_prices()
    returns, weights = compute_portfolio_returns(df, weights=[0.6, 0.4])
    assert len(returns) == 259
    assert weights == [0.6, 0.4]
    assert isinstance(returns, pd.Series)


def test_compute_drawdown_curve():
    df = _make_sample_prices()
    ret = df["AAPL"].pct_change().dropna()
    points, max_dd, peak, trough = compute_drawdown_curve(ret)
    assert len(points) == len(ret)
    assert max_dd <= 0.0
    assert peak is not None
    assert trough is not None


def test_compute_risk_metrics():
    df = _make_sample_prices()
    ret_a = df["AAPL"].pct_change().dropna()
    ret_b = df["MSFT"].pct_change().dropna()

    metrics = compute_risk_metrics(ret_a, benchmark_returns=ret_b, risk_free_rate=0.045)
    assert "sharpe_ratio" in metrics
    assert "sortino_ratio" in metrics
    assert "calmar_ratio" in metrics
    assert "var_95_percent" in metrics
    assert "cvar_95_percent" in metrics
    assert "beta" in metrics
    assert metrics["annualized_volatility_percent"] > 0


def test_compute_risk_metrics_warns_for_short_tail_sample():
    returns = pd.Series([0.01, -0.01] * 20)
    with pytest.warns(RuntimeWarning, match="fewer than 100"):
        compute_risk_metrics(returns)


def test_sharpe_and_sortino_use_arithmetic_excess_returns():
    returns = pd.Series([0.02, -0.01, 0.03, 0.00, 0.01])
    annualization_factor = 5.0
    risk_free_rate = 0.05
    periodic_rf = (1 + risk_free_rate) ** (1 / annualization_factor) - 1
    excess = returns - periodic_rf
    expected_sharpe = excess.mean() / excess.std() * np.sqrt(annualization_factor)
    expected_sortino = (
        excess.mean()
        * annualization_factor
        / (np.sqrt((np.minimum(excess, 0) ** 2).mean()) * np.sqrt(annualization_factor))
    )

    metrics = compute_risk_metrics(
        returns,
        risk_free_rate=risk_free_rate,
        annualization_factor=annualization_factor,
    )

    assert metrics["sharpe_ratio"] == round(expected_sharpe, 3)
    assert metrics["sortino_ratio"] == round(expected_sortino, 3)


def test_compute_correlation_and_covariance():
    df = _make_sample_prices()
    assets, corr, cov = compute_correlation_and_covariance(df)
    assert assets == ["AAPL", "MSFT"]
    assert corr["AAPL"]["AAPL"] == 1.0
    assert corr["AAPL"]["MSFT"] == corr["MSFT"]["AAPL"]
    assert cov["AAPL"]["AAPL"] > 0


def test_compute_risk_parity_weights():
    df = _make_sample_prices()
    weights = compute_risk_parity_weights(df)
    assert len(weights) == 2
    total_w = sum(w["weight_percent"] for w in weights)
    assert abs(total_w - 100.0) < 0.1


def test_compute_minimum_variance_weights():
    df = _make_sample_prices()
    weights = compute_minimum_variance_weights(df)
    assert len(weights) == 2
    total_w = sum(w["weight_percent"] for w in weights)
    assert abs(total_w - 100.0) < 0.1


def test_compute_rolling_beta():
    df = _make_sample_prices()
    ret_a = df["AAPL"].pct_change().dropna()
    ret_b = df["MSFT"].pct_change().dropna()
    points = compute_rolling_beta(ret_a, ret_b, window=30)
    assert len(points) > 0
    assert "date" in points[0]
    assert "beta" in points[0]


def test_run_moving_average_crossover():
    df = _make_sample_prices()
    res = run_moving_average_crossover(df["AAPL"], fast_window=10, slow_window=30, initial_capital=10000.0)
    assert res["strategy_name"] == "SMA Trend (10/30)"
    assert "total_return_percent" in res
    assert "cagr_percent" in res
    assert "win_rate_percent" in res
    assert "equity_curve" in res


def test_moving_average_slippage_reduces_equity_and_rejects_invalid_cost():
    prices = pd.Series(np.linspace(100, 150, 80), index=pd.date_range("2024-01-01", periods=80, freq="B"))
    free = run_moving_average_crossover(prices, fast_window=5, slow_window=10)
    charged = run_moving_average_crossover(prices, fast_window=5, slow_window=10, slippage_bps=25)
    assert charged["ending_capital"] < free["ending_capital"]
    with pytest.raises(ValueError, match="slippage_bps"):
        run_moving_average_crossover(prices, fast_window=5, slow_window=10, slippage_bps=-1)


def test_moving_average_slippage_charges_terminal_liquidation():
    prices = pd.Series(np.linspace(100, 150, 80), index=pd.date_range("2024-01-01", periods=80, freq="B"))
    free = run_moving_average_crossover(prices, fast_window=5, slow_window=10)
    charged = run_moving_average_crossover(prices, fast_window=5, slow_window=10, slippage_bps=25)
    assert charged["ending_capital"] < free["ending_capital"]


def test_run_rsi_mean_reversion():
    df = _make_sample_prices()
    res = run_rsi_mean_reversion(df["AAPL"], rsi_window=14, oversold=35.0, overbought=65.0, initial_capital=10000.0)
    assert "total_return_percent" in res
    assert "win_rate_percent" in res
    assert "equity_curve" in res


def test_rsi_slippage_reduces_equity():
    prices = pd.Series(
        100 + np.sin(np.linspace(0, 12 * np.pi, 120)) * 10,
        index=pd.date_range("2024-01-01", periods=120, freq="B"),
    )
    free = run_rsi_mean_reversion(prices, rsi_window=14, oversold=40, overbought=60)
    charged = run_rsi_mean_reversion(prices, rsi_window=14, oversold=40, overbought=60, slippage_bps=25)
    assert charged["ending_capital"] < free["ending_capital"]


def test_trade_statistics_use_net_pnl_and_preserve_gross_return():
    prices = pd.Series(
        100 + np.sin(np.linspace(0, 12 * np.pi, 120)) * 10,
        index=pd.date_range("2024-01-01", periods=120, freq="B"),
    )
    result = run_rsi_mean_reversion(prices, rsi_window=14, oversold=40, overbought=60, slippage_bps=1000)

    assert result["trades"]
    assert all(trade["gross_return_percent"] > 0 for trade in result["trades"])
    assert all(trade["return_percent"] < 0 for trade in result["trades"])
    assert result["win_rate_percent"] == 0.0
    assert result["profit_factor"] == 0.0


def test_execution_costs_use_absolute_signed_turnover():
    signal = pd.Series([-1.0, -1.0, -1.0])
    costs = _execution_costs(signal, 100.0)
    assert costs.tolist() == pytest.approx([0.01, 0.0, 0.01])


def test_compute_factor_regressions():
    df = _make_sample_prices()
    ret_a = df["AAPL"].pct_change().dropna()
    factors = pd.DataFrame({"MSFT": df["MSFT"].pct_change().dropna()})
    res = compute_factor_regressions(ret_a, factors)
    assert len(res["loadings"]) == 1
    assert res["loadings"][0]["factor"] == "MSFT"


@pytest.mark.parametrize("prices", [pd.DataFrame(), pd.DataFrame(index=[0, 1])])
def test_empty_portfolios_are_rejected(prices):
    with pytest.raises(ValueError, match="price column"):
        compute_portfolio_returns(prices)


@pytest.mark.parametrize("weights", [[1.0], [-0.5, 1.5], [0.0, 0.0], [float("nan"), 1.0]])
def test_invalid_portfolio_weights_are_rejected(weights):
    with pytest.raises(ValueError, match="weights"):
        compute_portfolio_returns(_make_sample_prices(), weights)


def test_risk_metrics_use_geometric_annualization_and_consistent_beta():
    dates = pd.date_range("2024-01-01", periods=12, freq="B")
    benchmark = pd.Series([0.01, -0.005, 0.012, -0.004, 0.008, 0.003] * 2, index=dates)
    asset = benchmark * 2
    metrics = compute_risk_metrics(asset, benchmark_returns=benchmark, risk_free_rate=0.0)
    expected = ((1 + asset).prod() ** (252 / len(asset)) - 1) * 100
    assert metrics["annualized_return_percent"] == round(expected, 2)
    assert metrics["beta"] == pytest.approx(2.0, abs=0.001)


def test_alpha_uses_arithmetic_annualized_returns_consistent_with_beta():
    benchmark = pd.Series([0.01, -0.005, 0.012, -0.004, 0.008, 0.003] * 2)
    asset = benchmark * 2
    metrics = compute_risk_metrics(asset, benchmark_returns=benchmark, risk_free_rate=0.05)
    beta = np.cov(asset, benchmark, ddof=1)[0, 1] / np.var(benchmark, ddof=1)
    periodic_rf = 1.05 ** (1 / 252) - 1
    expected = 252 * ((asset - periodic_rf).mean() - beta * (benchmark - periodic_rf).mean())
    assert metrics["alpha_percent"] == round(expected * 100, 2)


def test_total_loss_return_is_accepted():
    returns = pd.Series([-1.0, 0.01, -0.02, 0.03])
    benchmark = pd.Series([0.01, -0.01, 0.02, -0.02])
    metrics = compute_risk_metrics(returns, benchmark_returns=benchmark, risk_free_rate=0.0)
    assert metrics["annualized_return_percent"] == -100.0


def test_returns_below_total_loss_are_rejected():
    with pytest.raises(ValueError, match="at least -100%"):
        compute_risk_metrics(pd.Series([-1.01, 0.01]))


def test_alpha_uses_portfolio_return_from_aligned_period():
    portfolio = pd.Series(
        [0.20, 0.20, 0.20, 0.01, 0.02, 0.03],
        index=pd.date_range("2024-01-01", periods=6, freq="D"),
    )
    benchmark = pd.Series(
        [0.01, -0.02, 0.03],
        index=pd.date_range("2024-01-04", periods=3, freq="D"),
    )

    metrics = compute_risk_metrics(portfolio, benchmark_returns=benchmark, risk_free_rate=0.0)

    aligned_only = compute_risk_metrics(portfolio.loc[benchmark.index], benchmark_returns=benchmark, risk_free_rate=0.0)
    assert metrics["alpha_percent"] == aligned_only["alpha_percent"]


def test_incomplete_price_history_is_reported():
    prices = pd.DataFrame(
        {
            "OLD": [100.0, 101.0, 102.0, 103.0, 104.0],
            "NEW": [np.nan, np.nan, 50.0, 51.0, 52.0],
        }
    )

    with pytest.warns(RuntimeWarning, match="Dropped 2 of 5 price observations"):
        returns, _ = compute_portfolio_returns(prices)

    assert len(returns) == 2


def test_r_squared_is_none_with_constant_portfolio_returns():
    benchmark = pd.Series([0.01, -0.01, 0.02, -0.02, 0.005, -0.005] * 5)
    returns = pd.Series([0.02] * len(benchmark))

    metrics = compute_risk_metrics(returns, benchmark_returns=benchmark, risk_free_rate=0.0)

    assert metrics["beta"] == pytest.approx(0.0, abs=1e-12)
    assert metrics["r_squared"] is None


def test_unestimable_benchmark_statistics_are_not_fabricated():
    returns = pd.Series([0.01, -0.01, 0.02, -0.02, 0.005, -0.005])
    flat_benchmark = pd.Series([0.0] * len(returns))
    metrics = compute_risk_metrics(returns, benchmark_returns=flat_benchmark)
    assert metrics["beta"] is None
    assert metrics["alpha_percent"] is None
    assert metrics["r_squared"] is None


def test_undefined_ratio_metrics_are_not_fabricated():
    metrics = compute_risk_metrics(pd.Series([0.0] * 10), risk_free_rate=0.0)
    assert metrics["sharpe_ratio"] is None
    assert metrics["sortino_ratio"] is None
    assert metrics["calmar_ratio"] is None


def test_non_finite_risk_free_rate_is_rejected():
    with pytest.raises(ValueError, match="risk_free_rate"):
        compute_risk_metrics(pd.Series([0.01, -0.01]), risk_free_rate=float("nan"))


def test_allocation_risk_contributions_are_true_percentages():
    for calculate in (compute_risk_parity_weights, compute_minimum_variance_weights):
        allocations = calculate(_make_sample_prices())
        total = sum(item["risk_contribution_percent"] for item in allocations)
        assert total == pytest.approx(100.0, abs=0.05)


def test_backtest_liquidates_open_position_and_uses_final_equity():
    dates = pd.date_range("2020-01-01", periods=80, freq="B")
    prices = pd.Series(np.linspace(100, 180, len(dates)), index=dates)
    result = run_moving_average_crossover(prices, fast_window=2, slow_window=5, initial_capital=1000)
    assert result["trades"]
    assert result["trades"][-1]["exit_date"] == str(dates[-1].date())
    assert result["equity_curve"][-1]["equity"] == result["ending_capital"]
    assert result["profit_factor"] is None


def test_backtest_parameter_invariants():
    prices = _make_sample_prices()["AAPL"]
    with pytest.raises(ValueError, match="slow_window"):
        run_moving_average_crossover(prices, fast_window=20, slow_window=10)
    with pytest.raises(ValueError, match="thresholds"):
        run_rsi_mean_reversion(prices, oversold=80, overbought=20)


def test_wilder_rsi_sma_seed_and_recursive_update():
    prices = pd.Series(100 + np.r_[0, np.cumsum([10] + [-1] * 13 + [2, -3])])
    rsi = _wilder_rsi(prices, 14)
    assert rsi.iloc[:14].isna().all()
    assert rsi.iloc[14] == pytest.approx(100 * 10 / 23)
    average_gain, average_loss = 10 / 14, 13 / 14
    for offset, change in enumerate([2, -3], start=15):
        average_gain = (average_gain * 13 + max(change, 0)) / 14
        average_loss = (average_loss * 13 + max(-change, 0)) / 14
        assert rsi.iloc[offset] == pytest.approx(100 * average_gain / (average_gain + average_loss))


@pytest.mark.parametrize("change, expected", [(1, 100), (-1, 0), (0, 50)])
def test_wilder_rsi_one_sided_and_flat_prices(change, expected):
    rsi = _wilder_rsi(pd.Series(100 + change * np.arange(30)), 14)
    assert rsi.iloc[:14].isna().all()
    assert (rsi.iloc[14:] == expected).all()


def test_wilder_rsi_adapter_preserves_series_alignment_and_name():
    dates = pd.date_range("2024-01-01", periods=7, tz="America/New_York", name="observation")
    prices = pd.Series([10, 11, 10, 11, 8, 7, 8], index=dates, name="AAPL")
    result = _wilder_rsi(prices, 3)
    expected = pd.Series([np.nan, np.nan, np.nan, 200 / 3, 80 / 3, 800 / 39, 860 / 21], index=dates, name="AAPL")
    pd.testing.assert_series_equal(result, expected)


@pytest.mark.parametrize("values", [[], [10], [10, 11], [10, 11, 10]])
def test_wilder_rsi_short_series_has_only_warmup_values(values):
    prices = pd.Series(values, dtype=float)
    result = _wilder_rsi(prices, 3)
    assert result.index.equals(prices.index)
    assert len(result) == len(prices)
    assert result.isna().all()


def test_rsi_seed_triggers_entry_at_next_close():
    prices = pd.Series(
        100 + np.r_[0, np.cumsum([10] + [-1] * 13 + [0] * 15)],
        index=pd.date_range("2024-01-01", periods=30, freq="B"),
    )
    result = run_rsi_mean_reversion(prices, oversold=50, overbought=80)
    assert result["total_trades"] == 1
    assert result["trades"][0]["entry_date"] == str(prices.index[15].date())


@pytest.mark.parametrize("terminal_exit", [False, True])
def test_crossover_slippage_matches_close_equity_ledger(terminal_exit):
    # Signal at index 1, entry at index 2. Exit at index 4, either by
    # a signal from index 3 or by terminal liquidation.
    values = [100, 110, 120, 130, 150] if terminal_exit else [100, 110, 120, 90, 80, 70]
    prices = pd.Series(values, index=pd.date_range("2024-01-01", periods=len(values), freq="B"))
    result = run_moving_average_crossover(prices, fast_window=1, slow_window=2, slippage_bps=1000)
    expected_equity = 10000 * 0.9 * values[4] / values[2] * 0.9
    assert result["ending_capital"] == round(expected_equity, 2)
    assert result["total_trades"] == 1
    assert result["trades"][0]["profit_loss"] == round(expected_equity - 10000, 2)
    assert result["trades"][0]["return_percent"] == round((expected_equity / 10000 - 1) * 100, 2)


def test_rsi_slippage_matches_close_equity_ledger():
    prices = pd.Series(
        [100, 110] + list(range(109, 81, -1)),
        index=pd.date_range("2024-01-01", periods=30, freq="B"),
    )
    result = run_rsi_mean_reversion(prices, oversold=50, overbought=80, slippage_bps=1000)
    expected_equity = 10000 * 0.9 * prices.iloc[-1] / prices.iloc[15] * 0.9
    assert result["total_trades"] == 1
    assert result["ending_capital"] == round(expected_equity, 2)
    assert result["trades"][0]["profit_loss"] == round(expected_equity - 10000, 2)


def test_terminal_entry_and_exit_compound_costs_without_negative_equity():
    prices = pd.Series([100, 110, 120], index=pd.date_range("2024-01-01", periods=3, freq="B"))
    result = run_moving_average_crossover(prices, fast_window=1, slow_window=2, slippage_bps=7500)
    assert result["ending_capital"] == 625.0  # 10000 * 0.25 * 0.25
    assert result["trades"][0]["profit_loss"] == -9375.0
    assert result["trades"][0]["return_percent"] == -93.75


def test_portfolio_returns_keep_daily_target_weights():
    returns, _ = compute_portfolio_returns(pd.DataFrame({"A": [100, 200, 100], "B": [100, 100, 100]}))
    assert returns.tolist() == pytest.approx([0.5, -0.25])


def test_minimum_variance_ill_conditioned_matches_exhaustive_support_oracle():
    rng = np.random.default_rng(42)
    returns = rng.normal(0, 0.01, (252, 1)) + rng.normal(0, 0.00003, (252, 5))
    prices = pd.DataFrame(np.vstack([np.ones(5), np.cumprod(1 + returns, axis=0)]))
    cov = np.cov(returns.T)
    # Independent small-problem oracle: solve every possible active support.
    best_variance = float("inf")
    for mask in range(1, 1 << 5):
        support = [i for i in range(5) if mask & (1 << i)]
        sub_cov = cov[np.ix_(support, support)]
        weights = np.linalg.solve(sub_cov, np.ones(len(support)))
        weights /= weights.sum()
        if (weights >= 0).all():
            best_variance = min(best_variance, float(weights @ sub_cov @ weights))
    allocations = compute_minimum_variance_weights(prices)
    actual = np.array([allocation["weight_percent"] / 100 for allocation in allocations])
    assert (actual >= 0).all()
    assert actual.sum() == pytest.approx(1, abs=0.0003)
    actual /= actual.sum()  # Public weights are rounded to 0.01 percentage points.
    assert float(actual @ cov @ actual) == pytest.approx(best_variance, rel=1e-7)


def test_minimum_variance_singular_covariance_with_fewer_returns_than_assets():
    returns = np.array([[-0.01], [0.01], [0.02]]) * np.array([1, 2, 3, 4])
    prices = pd.DataFrame(np.vstack([np.ones(4), np.cumprod(1 + returns, axis=0)]))
    allocations = compute_minimum_variance_weights(prices)
    assert [allocation["weight_percent"] for allocation in allocations] == [100.0, 0.0, 0.0, 0.0]


def test_minimum_variance_duplicate_assets():
    prices = pd.DataFrame({"A": [100, 110, 105, 120], "B": [100, 110, 105, 120]})
    allocations = compute_minimum_variance_weights(prices)
    assert [allocation["weight_percent"] for allocation in allocations] == [50.0, 50.0]


def test_minimum_variance_correlated_assets_have_analytic_interior_solution():
    # Orthogonal common and residual returns: 80/20 cancels residual risk.
    common = np.array([1, 1, -1, -1]) * 0.01
    residual = np.array([1, -1, 1, -1]) * 0.00001
    returns = np.column_stack([common + residual, common - 4 * residual])
    prices = pd.DataFrame(np.vstack([np.ones(2), np.cumprod(1 + returns, axis=0)]))
    allocations = compute_minimum_variance_weights(prices)
    assert [allocation["weight_percent"] for allocation in allocations] == pytest.approx([80.0, 20.0], abs=0.01)
