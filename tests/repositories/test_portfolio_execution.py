"""Local portfolio computation must not monopolize Yahoo acquisition."""

import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pandas as pd

from openmarkets.core.quant import compute_correlation_and_covariance
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository
from openmarkets.providers.yahoo.repositories.portfolio import QuantPortfolioRepository


def test_another_yahoo_request_can_finish_during_local_portfolio_computation(monkeypatch):
    index = pd.date_range("2024-01-01", periods=5, tz="UTC")
    prices = pd.DataFrame(
        {"AAPL": [100.0, 102.0, 101.0, 105.0, 107.0], "MSFT": [50.0, 51.0, 49.0, 52.0, 53.0]}, index=index
    )
    monkeypatch.setattr("yfinance.download", Mock(return_value=pd.concat({"Close": prices}, axis=1)))
    entered, release = threading.Event(), threading.Event()

    def calculate(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=5)
        return compute_correlation_and_covariance(*args, **kwargs)

    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.portfolio.compute_correlation_and_covariance", calculate
    )
    history_call = Mock(return_value=pd.DataFrame({"Close": prices.AAPL}, index=index))
    monkeypatch.setattr("yfinance.Ticker", Mock(return_value=Mock(history=history_call)))
    runtime = ProviderRuntime(timeout=1, session=Mock())
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            portfolio = pool.submit(
                QuantPortfolioRepository(runtime=runtime).calculate_correlation_matrix, ["AAPL", "MSFT"]
            )
            try:
                assert entered.wait(timeout=2)
                history = pool.submit(YahooHistoryRepository(runtime=runtime).get_history, "OTHER")
                assert history.result(timeout=2).data_points[-1].close == 107
                assert not portfolio.done()
            finally:
                release.set()
            assert portfolio.result(timeout=2).assets == ["AAPL", "MSFT"]
    finally:
        release.set()
        runtime.close()
