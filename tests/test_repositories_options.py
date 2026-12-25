from types import SimpleNamespace

import pandas as pd
import pytest

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.providers.yahoo.repositories.options import YFinanceOptionsRepository
from openmarkets.schemas.options import OptionExpirationDate


def test_get_option_expiration_dates(monkeypatch):
    """Test that repository retrieves option expiration dates."""
    repo = YFinanceOptionsRepository()

    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker",
        lambda t, session=None: SimpleNamespace(options=["2020-01-01", "2020-02-01"]),
    )

    out = repo.get_option_expiration_dates("A")
    assert isinstance(out, list)
    assert isinstance(out[0], OptionExpirationDate)


def test_get_option_chain_and_call_put_options(monkeypatch):
    """Test that repository retrieves option chain with calls and puts."""
    repo = YFinanceOptionsRepository()

    calls = pd.DataFrame(
        [
            {
                "contractSymbol": "C1",
                "lastTradeDate": pd.Timestamp("2020-01-01T12:00:00Z"),
                "strike": 100.0,
                "lastPrice": 1.0,
                "bid": 0.5,
                "ask": 0.6,
                "change": 0.1,
                "percentChange": 1.0,
                "volume": 10,
                "openInterest": 100,
                "impliedVolatility": 0.2,
                "inTheMoney": False,
                "contractSize": "100",
                "currency": "USD",
            }
        ]
    )

    puts = pd.DataFrame([])

    class FakeOptionChain:
        def __init__(self, calls, puts):
            self.calls = calls
            self.puts = puts
            self.underlying = {"symbol": "A"}

    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker",
        lambda t, session=None: SimpleNamespace(option_chain=lambda date=None: FakeOptionChain(calls, puts)),
    )

    oc = repo.get_option_chain("A")
    assert oc.calls is not None
    assert len(oc.calls) == 1

    calls_list = repo.get_call_options("A")
    assert isinstance(calls_list, list)

    puts_list = repo.get_put_options("A")
    assert puts_list is None


def test_get_options_volume_analysis_and_helpers(monkeypatch):
    repo = YFinanceOptionsRepository()

    calls = pd.DataFrame(
        [
            {"volume": 10, "openInterest": 100},
            {"volume": 5, "openInterest": 50},
        ]
    )
    puts = pd.DataFrame(
        [
            {"volume": 3, "openInterest": 30},
        ]
    )

    class FakeOptionChain:
        def __init__(self):
            self.calls = calls
            self.puts = puts

    class FakeStock:
        def __init__(self):
            self.options = ["2020-01-01"]

        def option_chain(self, exp):
            return FakeOptionChain()

    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker", lambda t, session=None: FakeStock()
    )

    analysis = repo.get_options_volume_analysis("A")
    assert analysis.total_call_volume == 15
    assert analysis.total_put_volume == 3
    assert analysis.put_call_ratio_volume == pytest.approx(3 / 15)

    # _safe_ratio denominator 0
    assert repo._safe_ratio(1, 0) is None
    with pytest.raises(ProviderContractError, match="missing"):
        repo._get_column_sum(calls, "missing")
    assert repo._get_column_sum(calls, "volume") == 15


def test_get_options_by_moneyness_errors_and_success(monkeypatch):
    repo = YFinanceOptionsRepository()

    # missing price
    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker", lambda t, session=None: SimpleNamespace(info={})
    )
    with pytest.raises(DataUnavailableError):
        repo.get_options_by_moneyness("A")

    # with price and chain
    class FakeStock:
        def __init__(self):
            self.info = {"currentPrice": 100}
            self.options = ["2020-01-01"]

        def option_chain(self, exp):
            calls = pd.DataFrame([{"strike": 95, "impliedVolatility": 0.1}])
            puts = pd.DataFrame([{"strike": 105, "impliedVolatility": 0.2}])
            return SimpleNamespace(calls=calls, puts=puts)

    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker", lambda t, session=None: FakeStock()
    )

    res = repo.get_options_by_moneyness("A", moneyness_range=0.1)
    assert res.calls and res.puts


def test_get_options_skew_various_cases(monkeypatch):
    repo = YFinanceOptionsRepository()

    # chain None
    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker",
        lambda t, session=None: SimpleNamespace(option_chain=lambda expiry: None),
    )
    with pytest.raises(DataUnavailableError):
        repo.get_options_skew("A", "2020-01-01")

    # both empty
    class FakeStockEmpty:
        def __init__(self):
            self.options = ["d"]

        def option_chain(self, exp):
            return SimpleNamespace(calls=pd.DataFrame(), puts=pd.DataFrame())

    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker", lambda t, session=None: FakeStockEmpty()
    )
    with pytest.raises(DataUnavailableError):
        repo.get_options_skew("A")

    # missing columns
    calls = pd.DataFrame([{"volume": 1}])
    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker",
        lambda t, session=None: SimpleNamespace(
            option_chain=lambda exp: SimpleNamespace(calls=calls, puts=pd.DataFrame())
        ),
    )
    # Calls are malformed and puts are empty, so nothing usable remains.
    with pytest.raises(DataUnavailableError):
        repo.get_options_skew("A")

    # valid skew
    calls = pd.DataFrame([{"strike": 10, "impliedVolatility": 0.1}])
    puts = pd.DataFrame([{"strike": 9, "impliedVolatility": 0.2}])
    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.options.yf.Ticker",
        lambda t, session=None: SimpleNamespace(
            options=["d"], option_chain=lambda exp: SimpleNamespace(calls=calls, puts=puts)
        ),
    )
    res = repo.get_options_skew("A")
    assert res.call_skew and res.put_skew
