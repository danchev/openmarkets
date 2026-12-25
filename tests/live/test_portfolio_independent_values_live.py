"""Independent numerical checks on one captured, complete live Yahoo dataset.

The acquisition frame is replayed through the real repository/service/MCP path.
Oracles do not call production quant helpers. These checks validate calculations
on the captured observations, not an independent market-data source.
"""

import itertools
import math

import numpy as np
import pytest
from mcp import Client
from mcp.server import MCPServer

from openmarkets.core.runtime import ProviderRuntime
from openmarkets.providers.yahoo.repositories.portfolio import QuantPortfolioRepository
from openmarkets.providers.yahoo.services.portfolio import PortfolioService

ASSETS = ["AAPL", "MSFT", "GOOG"]
FACTORS = ["SPY", "QQQ", "IWM", "TLT", "GLD"]


@pytest.fixture(scope="module")
def live_prices(tmp_path_factory):
    runtime = ProviderRuntime()
    try:
        prices = QuantPortfolioRepository(runtime=runtime)._fetch_price_history(ASSETS + FACTORS, period="6mo")
        assert len(prices) > 100 and prices.index.is_unique and prices.index.is_monotonic_increasing
        # Keep this numerical oracle independent of the production gap-cleaning
        # policy. A gap needs a separate coverage/cleaning check, not silent fill.
        assert np.isfinite(prices.to_numpy()).all() and (prices > 0).all().all()
        prices.to_csv(tmp_path_factory.mktemp("live-quant") / "adjusted-prices.csv")
        yield runtime, prices
    finally:
        runtime.close()


@pytest.fixture
def replay(live_prices, monkeypatch):
    runtime, prices = live_prices
    repository = QuantPortfolioRepository(runtime=runtime)
    monkeypatch.setattr(repository, "_fetch_price_history", lambda tickers, **kwargs: prices[tickers].copy())
    server = MCPServer("Captured live price validation")
    PortfolioService(repository=repository, runtime=runtime).register_tool_methods(server)
    return server, prices


def returns(prices, names):
    values = prices[names].to_numpy()
    return values[1:] / values[:-1] - 1


@pytest.mark.asyncio
async def test_live_risk_and_correlation_against_array_formulas(replay):
    server, prices = replay
    samples = returns(prices, ASSETS)
    portfolio = samples @ np.array([0.5, 0.3, 0.2])
    wealth = np.r_[1, np.cumprod(1 + portfolio)]
    drawdown = 1 - np.min(wealth / np.maximum.accumulate(wealth))
    annual_return = np.prod(1 + portfolio) ** (365 / len(portfolio)) - 1
    volatility = np.std(portfolio, ddof=1) * np.sqrt(365)
    periodic_rf = 1.05 ** (1 / 365) - 1
    async with Client(server) as client:
        risk = await client.call_tool(
            "calculate_portfolio_risk_metrics",
            {
                "tickers": ASSETS,
                "weights": [0.5, 0.3, 0.2],
                "benchmark": "SPY",
                "period": "6mo",
                "risk_free_rate": 0.05,
                "annualization_factor": 365,
            },
        )
        assert not risk.is_error
        body = risk.structured_content
        assert body["sharpe_ratio"] == pytest.approx(round((portfolio.mean() - periodic_rf) * 365 / volatility, 3))
        assert body["calmar_ratio"] == pytest.approx(round(annual_return / drawdown, 3))
        assert body["annualized_volatility_percent"] == pytest.approx(round(volatility * 100, 2))
        assert body["max_drawdown_percent"] == pytest.approx(round(-drawdown * 100, 2))
        matrix = await client.call_tool(
            "calculate_asset_correlation_matrix",
            {
                "tickers": ASSETS,
                "period": "6mo",
                "annualization_factor": 365,
            },
        )
        assert not matrix.is_error
        for key, expected in (
            ("correlation_matrix", np.corrcoef(samples.T)),
            ("annualized_covariance_matrix", np.cov(samples.T) * 365),
        ):
            actual = matrix.structured_content[key]
            assert [[actual[a][b] for b in ASSETS] for a in ASSETS] == pytest.approx(np.round(expected, 4))


@pytest.mark.asyncio
async def test_live_factor_loadings_against_qr_regression(replay):
    server, prices = replay
    y = returns(prices, ["AAPL"])[:, 0]
    x = np.column_stack([np.ones(len(y)), returns(prices, FACTORS)])
    q, r = np.linalg.qr(x)
    coefficients = np.linalg.solve(r, q.T @ y)
    r_squared = 1 - np.sum((y - x @ coefficients) ** 2) / np.sum((y - y.mean()) ** 2)
    async with Client(server) as client:
        result = await client.call_tool(
            "calculate_factor_exposures",
            {
                "ticker": "AAPL",
                "period": "6mo",
                "annualization_factor": 365,
            },
        )
        assert not result.is_error
        body = result.structured_content
        assert [row["factor"] for row in body["loadings"]] == FACTORS
        assert [row["beta"] for row in body["loadings"]] == pytest.approx(np.round(coefficients[1:], 3))
        assert body["annualized_intercept_percent"] == pytest.approx(round(coefficients[0] * 36500, 2))
        assert body["r_squared"] == pytest.approx(round(r_squared, 3))


@pytest.mark.asyncio
async def test_live_allocations_against_covariance_and_active_set_optimum(replay):
    server, prices = replay
    covariance = np.cov(returns(prices, ASSETS).T) * 365
    candidates = []
    # Enumerate simplex faces; solve the equality-constrained problem on each.
    # This differs from the production projected-gradient optimizer.
    for size in range(1, len(ASSETS) + 1):
        for indices in itertools.combinations(range(len(ASSETS)), size):
            partial = np.linalg.solve(covariance[np.ix_(indices, indices)], np.ones(size))
            partial /= partial.sum()
            if np.min(partial) >= 0:
                weights = np.zeros(len(ASSETS))
                weights[list(indices)] = partial
                candidates.append(weights)
    optimum = min(candidates, key=lambda w: w @ covariance @ w)
    async with Client(server) as client:
        for tool in ("calculate_minimum_variance_portfolio", "calculate_risk_parity_weights"):
            result = await client.call_tool(tool, {"tickers": ASSETS, "period": "6mo", "annualization_factor": 365})
            assert not result.is_error
            rows = result.structured_content["allocations"]
            assert [row["ticker"] for row in rows] == ASSETS
            weights = np.array([row["weight_percent"] for row in rows]) / 100
            assert weights.sum() == pytest.approx(1, abs=0.0002)
            assert np.min(weights) >= 0
            weights /= weights.sum()
            contributions = weights * (covariance @ weights) / (weights @ covariance @ weights) * 100
            assert [row["risk_contribution_percent"] for row in rows] == pytest.approx(contributions, abs=0.1)
            if "minimum" in tool:
                assert weights == pytest.approx(optimum, abs=0.0002)
            else:
                assert contributions == pytest.approx(np.full(3, 100 / 3), abs=0.1)


def decisions(prices, strategy):
    values = prices.to_numpy()
    if strategy == "trend":
        return [
            int(math.fsum(values[i - 19 : i + 1]) / 20 > math.fsum(values[i - 99 : i + 1]) / 100) if i >= 99 else 0
            for i in range(len(values))
        ]
    changes = prices.diff().iloc[1:]
    gain = changes.clip(lower=0).iloc[4:].copy()
    loss = (-changes.clip(upper=0)).iloc[4:].copy()
    gain.iloc[0] = changes.clip(lower=0).iloc[:5].mean()
    loss.iloc[0] = (-changes.clip(upper=0)).iloc[:5].mean()
    rsi = 100 - 100 / (1 + gain.ewm(alpha=0.2, adjust=False).mean() / loss.ewm(alpha=0.2, adjust=False).mean())
    held, signal = False, []
    for timestamp in prices.index:
        value = rsi.get(timestamp, np.nan)
        if value < 45:
            held = True
        elif value > 55:
            held = False
        signal.append(int(held))
    return signal


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", ["trend", "mean_reversion"])
async def test_live_backtest_against_units_and_cash_ledger(replay, strategy):
    server, frame = replay
    ticker = "SPY" if strategy == "trend" else "AAPL"
    prices = frame[ticker]
    signals = decisions(prices, strategy)
    cash, units, trades = 20000.0, 0.0, 0
    curve = {}
    for i, (timestamp, price) in enumerate(prices.items()):
        # Mark held units, then execute yesterday's decision at today's close.
        desired = signals[i - 1] if i else 0
        if desired != bool(units):
            equity = cash + units * price
            if desired:
                units, cash = equity * 0.9995 / price, 0.0
                trades += 1
            else:
                cash, units = equity * 0.9995, 0.0
        if i == len(prices) - 1 and units:
            cash, units = units * price * 0.9995, 0.0
        curve[str(timestamp.date())] = cash + units * price
    assert trades > 0, "This sample must exercise transaction costs"
    options = (
        {"fast_window": 20, "slow_window": 100}
        if strategy == "trend"
        else {
            "rsi_window": 5,
            "oversold_threshold": 45,
            "overbought_threshold": 55,
        }
    )
    tool = "backtest_trend_following_strategy" if strategy == "trend" else "backtest_mean_reversion_strategy"
    async with Client(server) as client:
        result = await client.call_tool(
            tool,
            {
                "ticker": ticker,
                "period": "6mo",
                "initial_capital": 20000,
                "slippage_bps": 5,
                **options,
            },
        )
        assert not result.is_error
        body = result.structured_content
        assert body["ending_capital"] == pytest.approx(round(cash, 2))
        assert body["total_return_percent"] == pytest.approx(round((cash / 20000 - 1) * 100, 2))
        years = (prices.index[-1] - prices.index[0]).total_seconds() / (86400 * 365.25)
        assert body["cagr_percent"] == pytest.approx(round(((cash / 20000) ** (1 / years) - 1) * 100, 2))
        assert body["total_trades"] == trades
        for point in body["equity_curve"]:
            assert point["equity"] == pytest.approx(round(curve[point["date"]], 2))
