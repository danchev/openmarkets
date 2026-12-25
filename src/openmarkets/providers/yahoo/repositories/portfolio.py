"""Repository layer for quantitative portfolio risk calculations, allocation, and backtesting."""

from typing import Protocol, cast

import pandas as pd
import yfinance as yf
from curl_cffi.requests import Session

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, require_dataframe
from openmarkets.core.quant import (
    compute_correlation_and_covariance,
    compute_drawdown_curve,
    compute_factor_regressions,
    compute_minimum_variance_weights,
    compute_portfolio_returns,
    compute_risk_metrics,
    compute_risk_parity_weights,
    compute_rolling_beta,
    prepare_price_history,
    run_moving_average_crossover,
    run_rsi_mean_reversion,
)
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository
from openmarkets.schemas.portfolio import (
    AssetAllocationWeight,
    BacktestResult,
    CalculationAssumptions,
    CorrelationMatrixResult,
    DrawdownPoint,
    DrawdownSeriesResult,
    FactorExposuresResult,
    FactorLoading,
    ObservationSummary,
    PortfolioAllocationResult,
    PortfolioRiskMetrics,
    RollingBetaSeries,
    RollingMetricPoint,
)


class PortfolioRepository(Protocol):
    """Protocol defining the quantitative portfolio repository interface."""

    def calculate_portfolio_risk(
        self,
        tickers: list[str],
        weights: list[float] | None = None,
        benchmark: str = "SPY",
        period: str = "1y",
        risk_free_rate: float = 0.045,
        annualization_factor: float = 252.0,
    ) -> PortfolioRiskMetrics: ...

    def calculate_correlation_matrix(
        self,
        tickers: list[str],
        period: str = "1y",
        annualization_factor: float = 252.0,
    ) -> CorrelationMatrixResult: ...

    def calculate_risk_parity_weights(
        self,
        tickers: list[str],
        period: str = "1y",
        annualization_factor: float = 252.0,
    ) -> PortfolioAllocationResult: ...

    def calculate_minimum_variance_portfolio(
        self,
        tickers: list[str],
        period: str = "1y",
        annualization_factor: float = 252.0,
    ) -> PortfolioAllocationResult: ...

    def calculate_rolling_beta(
        self,
        ticker: str,
        benchmark: str = "SPY",
        window: int = 60,
        period: str = "2y",
    ) -> RollingBetaSeries: ...

    def calculate_drawdown_series(
        self,
        tickers: list[str],
        weights: list[float] | None = None,
        period: str = "2y",
    ) -> DrawdownSeriesResult: ...

    def backtest_trend_following_strategy(
        self,
        ticker: str,
        fast_window: int = 50,
        slow_window: int = 200,
        period: str = "5y",
        initial_capital: float = 10000.0,
        slippage_bps: float = 0.0,
    ) -> BacktestResult: ...

    def backtest_mean_reversion_strategy(
        self,
        ticker: str,
        rsi_window: int = 14,
        oversold_threshold: float = 30.0,
        overbought_threshold: float = 70.0,
        period: str = "2y",
        initial_capital: float = 10000.0,
        slippage_bps: float = 0.0,
    ) -> BacktestResult: ...

    def calculate_factor_exposures(
        self,
        ticker: str,
        period: str = "2y",
        annualization_factor: float = 252.0,
    ) -> FactorExposuresResult: ...


class QuantPortfolioRepository(ProviderAdapter):
    """Concrete repository executing quantitative portfolio mathematics and backtests."""

    @yahoo_operation
    def _fetch_price_history(
        self, tickers: list[str], period: str = "1y", session: "Session | None" = None
    ) -> pd.DataFrame:
        """Fetch historical close price DataFrame for one or multiple tickers."""
        cleaned_tickers = [t.strip().upper() for t in tickers if t.strip()]
        if not cleaned_tickers:
            raise ValueError("At least one ticker must be provided.")
        if len(cleaned_tickers) != len(set(cleaned_tickers)):
            raise ValueError("Ticker symbols must be unique.")

        session = session if session is not None else self.session
        df: pd.DataFrame
        if len(cleaned_tickers) == 1:
            hist = YahooHistoryRepository(session=session, runtime=self._runtime).get_frame(
                cleaned_tickers[0], period, adjusted=True
            )
            if hist.empty:
                raise DataUnavailableError(f"No price history found for ticker '{cleaned_tickers[0]}'.")
            df = pd.DataFrame({cleaned_tickers[0]: hist["Close"]})
        else:
            data = pd.DataFrame(
                yf.download(
                    cleaned_tickers,
                    period=period,
                    interval="1d",
                    session=session,
                    progress=False,
                    threads=False,
                    auto_adjust=True,
                    keepna=True,
                    timeout=self._runtime.timeout if self._runtime is not None else 10,
                )
            )
            if data.empty:
                raise DataUnavailableError(f"No price history found for tickers {cleaned_tickers}.")
            require_dataframe(data, "portfolio history", columns=("Close",))
            close_data = data["Close"]
            df = (
                pd.DataFrame({cleaned_tickers[0]: close_data})
                if isinstance(close_data, pd.Series)
                else pd.DataFrame(close_data)
            )
        missing = [ticker for ticker in cleaned_tickers if ticker not in df.columns]
        if missing:
            raise DataUnavailableError(f"No price history found for tickers {missing}.")
        price_matrix = pd.DataFrame(df[cleaned_tickers])
        # Acquisition preserves gaps: the quantitative core owns alignment
        # and cleaning so direct and provider-backed calculations agree.
        return price_matrix

    def calculate_portfolio_risk(
        self,
        tickers: list[str],
        weights: list[float] | None = None,
        benchmark: str = "SPY",
        period: str = "1y",
        risk_free_rate: float = 0.045,
        annualization_factor: float = 252.0,
    ) -> PortfolioRiskMetrics:
        """Calculate multi-asset portfolio Sharpe, Sortino, VaR, CVaR, Beta, and Max Drawdown."""
        session = self.session
        clean_tickers = [t.strip().upper() for t in tickers if t.strip()]
        if not clean_tickers:
            raise ValueError("At least one portfolio ticker must be provided.")
        if len(clean_tickers) != len(set(clean_tickers)):
            raise ValueError("Portfolio ticker symbols must be unique.")
        bench_sym = benchmark.strip().upper()
        if not bench_sym:
            raise ValueError("benchmark must not be empty")
        all_symbols = list(clean_tickers)
        if bench_sym not in all_symbols:
            all_symbols.append(bench_sym)

        price_df = self._fetch_price_history(all_symbols, period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        bench_returns = cast(pd.Series, price_df[bench_sym]).pct_change().dropna()

        portfolio_prices = cast(pd.DataFrame, price_df[[t for t in clean_tickers if t in price_df.columns]])
        port_returns, norm_w = compute_portfolio_returns(portfolio_prices, weights=weights)

        metrics = compute_risk_metrics(
            returns=port_returns,
            benchmark_returns=bench_returns,
            risk_free_rate=risk_free_rate,
            annualization_factor=annualization_factor,
        )

        return PortfolioRiskMetrics(
            assumptions=CalculationAssumptions(annualization_factor=annualization_factor),
            observations=ObservationSummary(**prepared.summary()),
            tickers=list(portfolio_prices.columns),
            weights=[round(w, 4) for w in norm_w],
            benchmark=benchmark.upper(),
            period=period,
            **metrics,
        )

    def calculate_correlation_matrix(
        self,
        tickers: list[str],
        period: str = "1y",
        annualization_factor: float = 252.0,
    ) -> CorrelationMatrixResult:
        """Calculate pairwise correlation matrix and covariance matrix across asset basket."""
        session = self.session
        price_df = self._fetch_price_history(tickers, period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        assets, corr_dict, cov_dict = compute_correlation_and_covariance(
            price_df, annualization_factor=annualization_factor
        )
        return CorrelationMatrixResult(
            assumptions=CalculationAssumptions(annualization_factor=annualization_factor),
            observations=ObservationSummary(**prepared.summary()),
            assets=assets,
            period=period,
            correlation_matrix=corr_dict,
            annualized_covariance_matrix=cov_dict,
        )

    def calculate_risk_parity_weights(
        self,
        tickers: list[str],
        period: str = "1y",
        annualization_factor: float = 252.0,
    ) -> PortfolioAllocationResult:
        """Calculate Inverse-Volatility Risk Parity asset allocation weights."""
        session = self.session
        price_df = self._fetch_price_history(tickers, period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        allocations = compute_risk_parity_weights(price_df, annualization_factor=annualization_factor)
        return PortfolioAllocationResult(
            assumptions=CalculationAssumptions(annualization_factor=annualization_factor),
            observations=ObservationSummary(**prepared.summary()),
            strategy="Equal Risk Contribution (Risk Parity)",
            period=period,
            allocations=[AssetAllocationWeight(**a) for a in allocations],
        )

    def calculate_minimum_variance_portfolio(
        self,
        tickers: list[str],
        period: str = "1y",
        annualization_factor: float = 252.0,
    ) -> PortfolioAllocationResult:
        """Calculate numerical long-only Minimum Variance portfolio allocation weights."""
        session = self.session
        price_df = self._fetch_price_history(tickers, period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        allocations = compute_minimum_variance_weights(price_df, annualization_factor=annualization_factor)
        return PortfolioAllocationResult(
            assumptions=CalculationAssumptions(annualization_factor=annualization_factor),
            observations=ObservationSummary(**prepared.summary()),
            strategy="Markowitz Minimum Variance Portfolio",
            period=period,
            allocations=[AssetAllocationWeight(**a) for a in allocations],
        )

    def calculate_rolling_beta(
        self,
        ticker: str,
        benchmark: str = "SPY",
        window: int = 60,
        period: str = "2y",
    ) -> RollingBetaSeries:
        """Calculate historical rolling window Beta sensitivity series against benchmark."""
        session = self.session
        sym = ticker.strip().upper()
        bench = benchmark.strip().upper()
        price_df = self._fetch_price_history(list(dict.fromkeys([sym, bench])), period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices

        ret_asset = cast(pd.Series, price_df[sym]).pct_change().dropna()
        ret_bench = cast(pd.Series, price_df[bench]).pct_change().dropna()

        points = compute_rolling_beta(ret_asset, ret_bench, window=window)
        current_b = points[-1]["beta"] if points else None

        return RollingBetaSeries(
            observations=ObservationSummary(**prepared.summary()),
            ticker=sym,
            benchmark=bench,
            window=window,
            current_beta=current_b,
            data_points=[RollingMetricPoint(**p) for p in points],
        )

    def calculate_drawdown_series(
        self,
        tickers: list[str],
        weights: list[float] | None = None,
        period: str = "2y",
    ) -> DrawdownSeriesResult:
        """Calculate historical underwater drawdown curve and maximum peak-to-trough decline."""
        session = self.session
        price_df = self._fetch_price_history(tickers, period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        port_returns, _ = compute_portfolio_returns(price_df, weights=weights)

        points, max_dd_pct, peak_dt, trough_dt = compute_drawdown_curve(port_returns)
        return DrawdownSeriesResult(
            observations=ObservationSummary(**prepared.summary()),
            portfolio=list(price_df.columns),
            max_drawdown_percent=max_dd_pct,
            peak_date=peak_dt,
            trough_date=trough_dt,
            data_points=[DrawdownPoint(**p) for p in points],
        )

    def backtest_trend_following_strategy(
        self,
        ticker: str,
        fast_window: int = 50,
        slow_window: int = 200,
        period: str = "5y",
        initial_capital: float = 10000.0,
        slippage_bps: float = 0.0,
    ) -> BacktestResult:
        """Backtest long or cash positions based on the fast and slow moving averages."""
        session = self.session
        sym = ticker.strip().upper()
        price_df = self._fetch_price_history([sym], period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        prices = cast(pd.Series, price_df[sym])

        raw = run_moving_average_crossover(
            prices=prices,
            fast_window=fast_window,
            slow_window=slow_window,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
        )

        return BacktestResult(
            ticker=sym,
            period=period,
            initial_capital=initial_capital,
            observations=ObservationSummary(**prepared.summary()),
            assumptions=CalculationAssumptions(
                rebalancing="binary long/cash positions executed at the next observation close",
                annualization_basis="elapsed calendar time for CAGR; 252 observations/year fallback for non-date indices",
            ),
            **raw,
        )

    def backtest_mean_reversion_strategy(
        self,
        ticker: str,
        rsi_window: int = 14,
        oversold_threshold: float = 30.0,
        overbought_threshold: float = 70.0,
        period: str = "2y",
        initial_capital: float = 10000.0,
        slippage_bps: float = 0.0,
    ) -> BacktestResult:
        """Execute RSI Mean-Reversion rule-based backtest."""
        session = self.session
        sym = ticker.strip().upper()
        price_df = self._fetch_price_history([sym], period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices
        prices = cast(pd.Series, price_df[sym])

        raw = run_rsi_mean_reversion(
            prices=prices,
            rsi_window=rsi_window,
            oversold=oversold_threshold,
            overbought=overbought_threshold,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
        )

        return BacktestResult(
            ticker=sym,
            period=period,
            initial_capital=initial_capital,
            observations=ObservationSummary(**prepared.summary()),
            assumptions=CalculationAssumptions(
                rebalancing="binary long/cash positions executed at the next observation close",
                annualization_basis="elapsed calendar time for CAGR; 252 observations/year fallback for non-date indices",
            ),
            **raw,
        )

    def calculate_factor_exposures(
        self,
        ticker: str,
        period: str = "2y",
        annualization_factor: float = 252.0,
    ) -> FactorExposuresResult:
        """Regress raw asset returns on ETF returns; report a descriptive raw-return intercept."""
        session = self.session
        sym = ticker.strip().upper()
        factors = [factor for factor in ["SPY", "QQQ", "IWM", "TLT", "GLD"] if factor != sym]
        if not factors:
            raise ValueError("At least one factor distinct from the target ticker is required")
        price_df = self._fetch_price_history([sym] + factors, period=period, session=session)
        prepared = prepare_price_history(price_df)
        price_df = prepared.prices

        asset_ret = cast(pd.Series, price_df[sym]).pct_change().dropna()
        factor_df = cast(pd.DataFrame, price_df[factors]).pct_change().dropna()

        entries = compute_factor_regressions(asset_ret, factor_df, annualization_factor=annualization_factor)
        return FactorExposuresResult(
            assumptions=CalculationAssumptions(annualization_factor=annualization_factor),
            observations=ObservationSummary(**prepared.summary()),
            ticker=sym,
            period=period,
            annualized_intercept_percent=entries["annualized_intercept_percent"],
            intercept_t_statistic=entries["intercept_t_statistic"],
            r_squared=entries["r_squared"],
            loadings=[FactorLoading.model_validate(loading) for loading in entries["loadings"]],
        )
