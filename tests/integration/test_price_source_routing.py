"""Real MCP dispatch through enabled sources and normalized price contracts."""

from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from mcp import Client

from openmarkets.core.config import Settings
from openmarkets.core.exceptions import ProviderUnavailableError
from openmarkets.core.mcpserver import create_mcp
from openmarkets.core.registry import get_registry
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.history import PriceHistoryRepository
from openmarkets.services.history import PriceHistoryService


@pytest.fixture
def sources(monkeypatch):
    dates = pd.date_range("2024-01-01", periods=6, tz="UTC")
    yahoo_history = Mock(return_value=pd.DataFrame({"Close": [100, 101, 102, 103, 104, 105]}, index=dates))
    ticker = Mock(return_value=SimpleNamespace(history=yahoo_history))
    monkeypatch.setattr("yfinance.Ticker", ticker)
    wsj = Mock(
        return_value={
            "TimeInfo": {"Ticks": [int(date.timestamp() * 1000) for date in dates]},
            "Series": [{"SeriesId": "s1", "DataTypes": ["Last"], "DataPoints": [[200 + i] for i in range(6)]}],
        }
    )
    monkeypatch.setattr("openmarkets.providers.wsj.repositories.history.fetch_wsj_timeseries", wsj)
    return ticker, yahoo_history, wsj


@pytest.mark.asyncio
async def test_identical_tool_routes_both_sources_and_keeps_cached_results_separate(sources):
    ticker, yahoo, wsj = sources
    server = create_mcp(Settings(modules="stock,technical_analysis", providers="yahoo,wsj"))
    async with Client(server) as client:
        for source, price in (("yahoo", 105), ("wsj", 205), ("yahoo", 105), ("wsj", 205)):
            result = await client.call_tool("get_history", {"ticker": "AAPL", "source": source, "extended_hours": True})
            assert not result.is_error, result.content
            assert result.structured_content["source"] == source
            assert result.structured_content["data_points"][-1]["close"] == price
            assert result.structured_content["extended_hours"] is True
        indicator = await client.call_tool("get_sma", {"ticker": "AAPL", "source": "wsj", "window": 3})
        assert not indicator.is_error, indicator.content
        assert indicator.structured_content["data_points"][-1]["value"] == 204
        assert indicator.structured_content["adjustment"] == "wsj_native"
    assert yahoo.call_count == 1
    assert wsj.call_count == 2  # history and a differently configured SMA request
    assert yahoo.call_args.kwargs["prepost"] is True
    assert yahoo.call_args.kwargs["auto_adjust"] is False


@pytest.mark.asyncio
async def test_wsj_only_schema_and_dispatch_reject_yahoo_without_touching_it(sources):
    ticker, _, wsj = sources
    server = create_mcp(Settings(modules="stock,technical_analysis", providers="wsj"))
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        source_schema = tools["get_history"].input_schema["properties"]["source"]
        assert source_schema["anyOf"][0]["const"] == "wsj"
        assert not any(name.startswith("get_wsj_") for name in tools)
        implicit = await client.call_tool("get_history", {"ticker": "AAPL"})
        assert not implicit.is_error, implicit.content
        assert implicit.structured_content["source"] == "wsj"
        disabled = await client.call_tool("get_history", {"ticker": "AAPL", "source": "yahoo"})
        assert disabled.is_error
        adjusted = await client.call_tool("get_history", {"ticker": "AAPL", "adjusted": True})
        assert adjusted.is_error
        old = await client.call_tool("get_wsj_stock_history", {"ticker": "AAPL"})
        assert old.is_error
    ticker.assert_not_called()
    assert wsj.call_count == 1


def test_yahoo_native_and_total_return_options_are_explicit(sources):
    _, yahoo, _ = sources
    service = PriceHistoryService()
    native = service.get_history("AAPL", source="yahoo")
    adjusted = service.get_history("AAPL", source="yahoo", adjusted=True)
    assert native.adjustment == "yahoo_split_adjusted"
    assert adjusted.adjustment == "yahoo_split_dividend_adjusted"
    assert yahoo.call_args_list[0].kwargs["auto_adjust"] is False
    assert yahoo.call_args_list[1].kwargs["auto_adjust"] is True


def test_a_provider_outage_never_switches_sources(sources):
    _, yahoo, wsj = sources
    yahoo.side_effect = ProviderUnavailableError("Yahoo is unavailable")
    with pytest.raises(ProviderUnavailableError, match="Yahoo is unavailable"):
        PriceHistoryRepository().get_history("AAPL", source="yahoo")
    wsj.assert_not_called()


@pytest.mark.parametrize(
    "enabled,expected",
    [({"yahoo"}, "yahoo"), ({"wsj"}, "wsj"), ({"yahoo", "wsj"}, "yahoo")],
)
def test_direct_history_and_service_defaults_agree_with_the_capability_policy(sources, enabled, expected):
    declared = get_registry().tool_sources("stock", "get_history")
    assert next(source for source in declared if source in enabled) == expected
    runtime = ProviderRuntime(session=Mock(), providers=frozenset(enabled))
    try:
        direct = PriceHistoryRepository(runtime=runtime).get_history("AAPL")
        published = PriceHistoryService(runtime=runtime).get_history("AAPL")
        assert direct.source == published.source == expected
        assert direct.data_points == published.data_points
        if expected == "yahoo":
            sources[2].assert_not_called()
        else:
            sources[0].assert_not_called()
    finally:
        runtime.close()


def test_both_history_entry_points_reject_runtimes_without_a_price_source(sources):
    runtime = ProviderRuntime(session=Mock(), providers=frozenset({"fred"}))
    try:
        for reader in (PriceHistoryRepository(runtime=runtime), PriceHistoryService(runtime=runtime)):
            with pytest.raises(ValueError):
                reader.get_history("AAPL")
        sources[0].assert_not_called()
        sources[2].assert_not_called()
    finally:
        runtime.close()


@pytest.mark.asyncio
async def test_source_schema_is_independent_between_servers(sources):
    first = create_mcp(Settings(modules="stock", providers="wsj"))
    second = create_mcp(Settings(modules="stock", providers="yahoo,wsj"))
    try:
        async with Client(first) as client:
            listing = await client.list_tools()
            assert listing.tools[0].input_schema["properties"]["source"]["anyOf"][0]["const"] == "wsj"
        async with Client(second) as client:
            tool = next(tool for tool in (await client.list_tools()).tools if tool.name == "get_history")
            assert set(tool.input_schema["properties"]["source"]["anyOf"][0]["enum"]) == {"yahoo", "wsj"}
    finally:
        first.close()
        second.close()


def test_yahoo_preserves_missing_observations_and_their_dates(sources):
    _, yahoo, _ = sources
    yahoo.return_value = pd.DataFrame(
        {"Close": [100, None, 121]}, index=pd.date_range("2024-01-01", periods=3, tz="UTC")
    )
    result = PriceHistoryRepository().get_history("AAPL", source="yahoo")
    assert [point.close for point in result.data_points] == [100, None, 121]
    assert yahoo.call_args.kwargs["keepna"] is True


def test_duplicate_source_dates_are_rejected_instead_of_double_counted(sources):
    from openmarkets.core.exceptions import ProviderContractError

    _, yahoo, _ = sources
    yahoo.return_value = pd.DataFrame({"Close": [100, 110]}, index=pd.DatetimeIndex(["2024-01-01", "2024-01-01"]))
    with pytest.raises(ProviderContractError, match="unique, increasing"):
        PriceHistoryRepository().get_history("AAPL", source="yahoo")


def test_yahoo_reported_absence_is_translated_without_claiming_delisting(sources):
    from yfinance.exceptions import YFPricesMissingError

    from openmarkets.core.exceptions import DataUnavailableError

    _, yahoo, wsj = sources
    yahoo.side_effect = YFPricesMissingError("AAPL", "provider has no observations")
    with pytest.raises(DataUnavailableError) as caught:
        PriceHistoryRepository().get_history("AAPL", source="yahoo")
    assert "possibly delisted" not in str(caught.value)
    wsj.assert_not_called()


@pytest.mark.parametrize("source,adjustment", [("wsj", "yahoo_split_adjusted"), ("yahoo", "wsj_native")])
def test_provenance_cannot_claim_another_sources_adjustment(source, adjustment):
    from pydantic import ValidationError

    from openmarkets.schemas.history import PriceHistory

    with pytest.raises(ValidationError, match="does not match"):
        PriceHistory(
            symbol="AAPL",
            source=source,
            adjustment=adjustment,
            period="1y",
            interval="1d",
            extended_hours=False,
            data_points=[],
        )


@pytest.mark.parametrize("close", [True, "100", float("inf")])
def test_malformed_yahoo_prices_are_not_coerced_into_financial_observations(sources, close):
    from openmarkets.core.exceptions import ProviderContractError

    _, yahoo, _ = sources
    yahoo.return_value = pd.DataFrame({"Close": [close]}, index=pd.date_range("2024-01-01", periods=1, tz="UTC"))
    with pytest.raises(ProviderContractError):
        PriceHistoryRepository().get_history("AAPL", source="yahoo")


def test_an_unnamed_numeric_index_cannot_fabricate_observation_dates(sources):
    from openmarkets.core.exceptions import ProviderContractError

    _, yahoo, _ = sources
    yahoo.return_value = pd.DataFrame({"Close": [100, 110]})
    with pytest.raises(ProviderContractError, match="real dates or ISO timestamps"):
        PriceHistoryRepository().get_history("AAPL", source="yahoo")
