"""Provider-shaped regressions discovered during the interface design review."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from openmarkets.core.config import Settings
from openmarkets.core.exceptions import ProviderContractError, ProviderUnavailableError
from openmarkets.core.quant import compute_portfolio_returns
from openmarkets.providers.sec.repository import SECEDGARRepository
from openmarkets.providers.wsj.client import decode_wsj_bars, decode_wsj_series
from openmarkets.providers.wsj.repositories.commodities import WSJCommoditiesRepository
from openmarkets.providers.wsj.repositories.forex import WSJForexRepository
from openmarkets.providers.yahoo.repositories.analysis import YFinanceAnalysisRepository
from openmarkets.providers.yahoo.repositories.portfolio import QuantPortfolioRepository
from openmarkets.providers.yahoo.repositories.stock import YFinanceStockRepository
from openmarkets.providers.yahoo.services.crypto import CryptoService
from openmarkets.schemas.financials import FinancialCalendar


def test_nullable_calendar_accepts_explicit_provider_null():
    calendar = FinancialCalendar.model_validate({"Dividend Date": None, "Ex-Dividend Date": None})
    assert calendar.dividend_date is None
    assert calendar.ex_dividend_date is None


def test_recommendation_changes_preserve_date_and_rating_meaning(monkeypatch):
    frame = pd.DataFrame(
        [{"Firm": "Example", "ToGrade": "Buy", "FromGrade": "Hold", "Action": "up"}],
        index=pd.DatetimeIndex(["2024-01-02"], name="GradeDate"),
    )
    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.analysis.yf.Ticker",
        lambda *a, **kw: SimpleNamespace(upgrades_downgrades=frame),
    )
    change = YFinanceAnalysisRepository().get_recommendation_changes("AAPL")[0]
    assert change.date == pd.Timestamp("2024-01-02")
    assert (change.to_rating, change.from_rating, change.firm) == ("Buy", "Hold", "Example")


@pytest.mark.parametrize(
    "module,operation",
    [
        ("forex", lambda: WSJForexRepository().get_forex_history("EURUSD")),
        ("commodities", lambda: WSJCommoditiesRepository().get_commodity_history("GOLD")),
    ],
)
def test_missing_close_is_never_replaced_with_open(monkeypatch, module, operation):
    raw = {"TimeInfo": {"Ticks": [1700000000000]}, "Series": [{"DataPoints": [[100, 110, 90, None]]}]}
    monkeypatch.setattr(f"openmarkets.providers.wsj.repositories.{module}.fetch_wsj_timeseries", lambda **kw: raw)
    assert operation().data_points == []


def test_sec_fallback_does_not_hide_provider_outage(monkeypatch):
    monkeypatch.setattr("openmarkets.providers.sec.repository.resolve_cik", lambda *a, **kw: ("0000320193", "Apple"))
    monkeypatch.setattr("openmarkets.providers.sec.repository.fetch_sec_company_facts", lambda *a, **kw: {"facts": {}})

    def offline(*args, **kwargs):
        raise ConnectionError("provider offline")

    monkeypatch.setattr("openmarkets.providers.sec.repository.fetch_sec_concept", offline)
    with pytest.raises(ProviderUnavailableError, match="provider offline"):
        SECEDGARRepository().get_xbrl_concept_timeseries("AAPL")


def test_malformed_fast_info_is_not_an_invalid_symbol(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(fast_info={"currency": "USD"}))
    with pytest.raises(ProviderContractError):
        YFinanceStockRepository().get_fast_info("AAPL")


def test_crypto_watchlist_uses_injected_session(monkeypatch):
    seen = []
    from openmarkets.providers.yahoo.repositories.crypto import YFinanceCryptoRepository

    session = Mock()
    repository = YFinanceCryptoRepository(session=session)
    service = CryptoService(repository=repository, session=session)
    monkeypatch.setattr(repository, "get_crypto_info", lambda symbol: seen.append(repository.session))
    service.get_top_cryptocurrencies(2)
    assert seen == [session, session]


def test_price_acquisition_preserves_numerical_cleaning_policy(monkeypatch):
    prices = pd.DataFrame(
        {"A": [100, 110, 121, 133.1], "B": [100, np.nan, 100, 100]},
        index=pd.date_range("2024-01-01", periods=4),
    )
    monkeypatch.setattr(
        "openmarkets.providers.yahoo.repositories.portfolio.yf.download",
        lambda *a, **kw: pd.concat({"Close": prices}, axis=1),
    )
    acquired = QuantPortfolioRepository()._fetch_price_history(["A", "B"])
    pd.testing.assert_series_equal(compute_portfolio_returns(acquired)[0], compute_portfolio_returns(prices)[0])


def test_rolling_beta_against_self_does_not_duplicate_provider_symbol(monkeypatch):
    prices = pd.DataFrame({"SPY": [100, 102, 101, 104, 103]}, index=pd.date_range("2024-01-01", periods=5))
    repository = QuantPortfolioRepository()
    fetch = Mock(return_value=prices)
    monkeypatch.setattr(repository, "_fetch_price_history", fetch)
    result = repository.calculate_rolling_beta("SPY", "SPY", window=2)
    assert fetch.call_args.args[0] == ["SPY"]
    assert result.current_beta == 1.0


@pytest.mark.parametrize(
    "ticks,rows",
    [([1, 2], [[1]]), ([2, 1], [[1], [2]]), ([1, 1], [[1], [2]]), ([1], [[float("nan")]]), ([1], ["bad"])],
)
def test_wsj_decoder_rejects_corruption_instead_of_truncating(ticks, rows):
    with pytest.raises(ProviderContractError):
        decode_wsj_series({"TimeInfo": {"Ticks": ticks}, "Series": [{"DataPoints": rows}]})


def test_public_constraints_reach_mcp_schema():
    from openmarkets.core.mcpserver import create_mcp, export_schema

    contracts = {tool["name"]: tool for tool in export_schema(create_mcp(Settings(profile="full")))}
    tools = {name: tool["inputSchema"] for name, tool in contracts.items()}
    assert "enum" in tools["get_market_summary"]["$defs"]["MarketType"]
    assert tools["get_market_status"]["$defs"]["MarketStatusRegion"]["enum"] == ["US"]
    assert "enum" in tools["get_sector_overview"]["$defs"]["SectorEnum"]
    count = tools["search_screener_matches"]["properties"]["count"]
    assert (count["minimum"], count["maximum"]) == (1, 250)
    for name, model in (("get_option_chain", "CallOption"), ("get_options_skew", "SkewPoint")):
        quote = contracts[name]["outputSchema"]["$defs"][model]["properties"]["quote_status"]
        assert quote["readOnly"] and "crossed" in quote["enum"]
    concept = tools["get_sec_xbrl_concept_timeseries"]["properties"]["concept"]["description"]
    assert "changes in case" in concept and "case-sensitive US-GAAP tag" in concept
    trend = contracts["backtest_trend_following_strategy"]["description"]
    assert "first eligible observation" in trend and "next close" in trend


def test_yield_curve_does_not_compare_different_dates(monkeypatch):
    from openmarkets.providers.wsj.repositories.fixed_income import WSJFixedIncomeRepository
    from openmarkets.schemas.fixed_income import FixedIncomeHistory, TreasuryYieldPoint

    repository = WSJFixedIncomeRepository()

    def history(maturity, **kwargs):
        date = "2024-01-01" if maturity == "US02Y" else "2024-01-02"
        return FixedIncomeHistory(
            maturity=maturity,
            name=maturity,
            data_points=[TreasuryYieldPoint(maturity=maturity, name=maturity, yield_percent=4, date=date, timestamp=1)],
        )

    monkeypatch.setattr(repository, "get_yield_history", history)
    curve = repository.get_treasury_yield_curve()
    assert curve.as_of_date == "2024-01-02"
    assert curve.mixed_observation_dates is True
    assert curve.spread_2y_10y_bps is None
    assert curve.is_inverted is None
    assert curve.spread_3m_10y_bps == 0


def test_xbrl_latest_prefers_newer_filing_and_preserves_duration(monkeypatch):
    monkeypatch.setattr("openmarkets.providers.sec.repository.resolve_cik", lambda *a, **kw: ("0000320193", "Apple"))
    units = [
        {"start": "2023-01-01", "end": "2023-12-31", "val": 10, "filed": "2024-02-01"},
        {"start": "2023-01-01", "end": "2023-12-31", "val": 11, "filed": "2024-03-01"},
    ]
    monkeypatch.setattr(
        "openmarkets.providers.sec.repository.fetch_sec_company_facts",
        lambda *a, **kw: {"facts": {"us-gaap": {"Revenues": {"units": {"USD": units}}}}},
    )
    result = SECEDGARRepository().get_xbrl_concept_timeseries("AAPL")
    assert result.latest_value == 11
    assert result.observations[0].start == "2023-01-01"
    assert "filing date" in result.selection_policy


def test_wsj_reordered_named_series_and_fields_keep_their_meaning():
    raw = {
        "TimeInfo": {"Ticks": [1700000000000]},
        "Series": [
            {"SeriesId": "i3", "DataPoints": [[500]]},
            {"SeriesId": "s1", "DataTypes": ["Last", "Low", "Open", "High"], "DataPoints": [[105, 99, 100, 110]]},
        ],
    }
    bar = decode_wsj_bars(raw, volume=True)[0]
    assert (bar["close"], bar["open"], bar["high"], bar["low"], bar["volume"]) == (105, 100, 110, 99, 500)


@pytest.mark.parametrize("raw", [{}, {"TimeInfo": {"Ticks": [1]}, "Series": []}])
def test_wsj_missing_mandatory_price_series_is_a_contract_error(raw):
    with pytest.raises(ProviderContractError):
        decode_wsj_series(raw)


def test_public_volatility_uses_requested_calendar(monkeypatch):
    from openmarkets.repositories.technical_analysis import YFinanceTechnicalAnalysisRepository

    prices = pd.DataFrame({"Close": [100, 105, 102, 108]}, index=pd.date_range("2024-01-01", periods=4))
    monkeypatch.setattr(
        "yfinance.Ticker",
        lambda *args, **kwargs: SimpleNamespace(history=lambda **kw: prices),
    )
    repository = YFinanceTechnicalAnalysisRepository()
    result = repository.get_volatility_metrics("BTC-USD", annualization_factor=365)
    assert result["annualization_factor"] == 365
    assert result["annualized_volatility"] == pytest.approx(prices.Close.pct_change().std() * np.sqrt(365))


def test_public_support_levels_report_missing_nearest_values(monkeypatch):
    from openmarkets.repositories.technical_analysis import YFinanceTechnicalAnalysisRepository

    prices = pd.DataFrame(
        {"Close": [100] * 4, "High": [100] * 4, "Low": [100] * 4},
        index=pd.date_range("2024-01-01", periods=4, tz="UTC"),
    )
    monkeypatch.setattr(
        "yfinance.Ticker",
        lambda *args, **kwargs: SimpleNamespace(history=lambda **kw: prices),
    )
    result = YFinanceTechnicalAnalysisRepository().get_support_resistance_levels("AAPL")
    assert result["resistance_levels"] == result["support_levels"] == []
    assert result["nearest_resistance"] is result["nearest_support"] is None


def test_malformed_fred_observation_is_not_silently_omitted():
    from openmarkets.providers.fred.client import fetch_fred_timeseries

    session = Mock()
    session.get.return_value = SimpleNamespace(status_code=200, text="observation_date,CPIAUCSL\n2024-01-01,nan\n")
    with pytest.raises(ProviderContractError, match="Non-finite"):
        fetch_fred_timeseries("CPIAUCSL", session=session)
    assert "timeout" not in session.get.call_args.kwargs


def test_permanent_http_failure_is_classified_without_retry(monkeypatch):
    from curl_cffi.requests.exceptions import HTTPError

    from openmarkets.core.http import retry_with_backoff
    from openmarkets.core.provider import provider_operation

    failure = HTTPError("not found", response=SimpleNamespace(status_code=404))
    operation = Mock(side_effect=failure)
    wrapped = provider_operation(retry_with_backoff()(operation))
    from openmarkets.core.exceptions import DataUnavailableError

    with pytest.raises(DataUnavailableError):
        wrapped()
    operation.assert_called_once()
