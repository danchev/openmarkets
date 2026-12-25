"""Source-neutral index identities and provenance over Yahoo observations."""

from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd

from openmarkets.core.ports import BENCHMARKS
from openmarkets.providers.yahoo.repositories.markets import YAHOO_BENCHMARK_SYMBOLS, YFinanceMarketsRepository


def test_yahoo_benchmarks_report_the_same_basket_with_yahoo_provenance(monkeypatch):
    history = Mock(
        return_value=pd.DataFrame({"Close": [10, 20]}, index=pd.date_range("2024-01-01", periods=2, tz="UTC"))
    )
    ticker = Mock(return_value=SimpleNamespace(history=history))
    monkeypatch.setattr("yfinance.Ticker", ticker)
    result = YFinanceMarketsRepository().get_global_indices()
    assert {quote.symbol for quote in result.indices} == {alias for alias, _, _ in BENCHMARKS}
    assert result.source == "yahoo" and result.adjustment == "yahoo_split_adjusted"
    assert all(quote.value == 20 and quote.source == "yahoo" and quote.date == "2024-01-02" for quote in result.indices)
    assert not result.missing_symbols
    assert {call.args[0] for call in ticker.call_args_list} == set(YAHOO_BENCHMARK_SYMBOLS.values())
    assert set(YAHOO_BENCHMARK_SYMBOLS) == {alias for alias, _, _ in BENCHMARKS}


def test_yahoo_vix_uses_vix_symbol_and_reports_source(monkeypatch):
    ticker = Mock(
        return_value=SimpleNamespace(
            history=lambda **kw: pd.DataFrame({"Close": [18.5]}, index=pd.date_range("2024-01-01", periods=1, tz="UTC"))
        )
    )
    monkeypatch.setattr("yfinance.Ticker", ticker)
    result = YFinanceMarketsRepository().get_volatility_vix()
    assert result.symbol == "VIX" and result.value == 18.5 and result.source == "yahoo"
    assert ticker.call_args.args[0] == "^VIX"
