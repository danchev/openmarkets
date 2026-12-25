"""Selected providers expose their real tools and retain working MCP dispatch."""

import json
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mcp import Client
from pydantic import ValidationError

from openmarkets.core.config import Settings
from openmarkets.core.dependencies import MissingProviderDependencyError
from openmarkets.core.mcpserver import create_mcp

# The shared public ownership fixture is independent of the production catalog.
# In particular get_sec_filings belongs to Yahoo, while direct SEC EDGAR tools
# belong to SEC, and fertilizers belong to Green Markets.
EXPECTED_TOOLS = {
    provider: set(names)
    for provider, names in json.loads(
        (Path(__file__).parents[1] / "fixtures/tool_providers.json").read_text(encoding="utf-8")
    ).items()
}


@pytest.mark.asyncio
async def test_provider_tool_surfaces_match_capabilities_and_form_the_complete_union():
    seen = set()
    counts = []
    for provider, expected in EXPECTED_TOOLS.items():
        server = create_mcp(Settings(profile="full", providers=provider))
        async with Client(server) as client:
            actual = {tool.name for tool in (await client.list_tools()).tools}
        assert actual == expected
        seen.update(actual)
        counts.append(len(actual))
    assert counts == [92, 25, 9, 9, 1]
    server = create_mcp(Settings(profile="full"))
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == seen
    assert len(seen) == 125


@pytest.mark.asyncio
async def test_explicit_modules_override_profile_and_accept_hyphens_and_duplicates():
    server = create_mcp(Settings(profile="sec", modules=" stock,technical-analysis,stock ", providers=" WSJ,wsj "))
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == {
            "get_history",
            "get_sma",
            "get_ema",
            "get_rsi",
            "get_macd",
            "get_bollinger_bands",
            "get_technical_indicators",
            "get_volatility_metrics",
            "get_support_resistance_levels",
        }
        # Filtering removes dispatch, not merely discovery metadata.
        result = await client.call_tool("get_info", {"ticker": "AAPL"})
        assert result.is_error


@pytest.mark.asyncio
async def test_multiple_selected_providers_form_the_union():
    server = create_mcp(Settings(profile="full", providers="sec,fred"))
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == EXPECTED_TOOLS["sec"] | EXPECTED_TOOLS[
            "fred"
        ]


class FixtureTransport:
    """Serve actual external payload shapes at the HTTP boundary, without I/O."""

    def __init__(self):
        self.urls = []
        self.closed = False

    def get(self, url, **kwargs):
        self.urls.append(url)
        if url.startswith("https://api.wsj.net/"):
            payload = {"TimeInfo": {"Ticks": [1704067200000]}, "Series": [{"DataPoints": [[18.5]]}]}
        elif url == "https://data.sec.gov/submissions/CIK0000320193.json":
            payload = {"name": "Apple Inc.", "sic": "3571"}
        elif url == "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFF":
            return SimpleNamespace(status_code=200, text="observation_date,DFF\n2024-01-01,5.33\n")
        elif url.startswith("https://fertilizerpricing.com/"):
            payload = [{"data": [[1704067200000, 512.75]]}]
        else:
            raise AssertionError(f"Unexpected network request: {url}")
        return SimpleNamespace(status_code=200, json=lambda: payload, raise_for_status=lambda: None)

    def close(self):
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "tool_name", "arguments", "field", "expected"),
    [
        ("yahoo", "get_info", {"ticker": "AAPL", "fields": ["currency"]}, "currency", "USD"),
        ("wsj", "get_volatility_vix", {}, "value", 18.5),
        ("sec", "get_sec_company_profile", {"ticker": "320193"}, "cik", "0000320193"),
        ("fred", "get_macroeconomic_series", {"series_id": "DFF"}, "latest_value", 5.33),
        ("greenmarkets", "get_fertilizer_price_index", {}, "latest_price", 512.75),
    ],
)
async def test_selected_provider_executes_through_mcp_and_repository(
    monkeypatch, provider, tool_name, arguments, field, expected
):
    transport = FixtureTransport()
    monkeypatch.setattr("curl_cffi.requests.Session", lambda **kwargs: transport)
    if provider == "yahoo":
        monkeypatch.setattr(
            "yfinance.Ticker", lambda *args, **kwargs: SimpleNamespace(info={"currency": "USD", "marketCap": 1000})
        )
    server = create_mcp(Settings(profile="full", providers=provider))
    async with Client(server) as client:
        result = await client.call_tool(tool_name, arguments)
        assert not result.is_error, result.content
        body = result.structured_content["result"] if provider == "yahoo" else result.structured_content
        assert body[field] == expected
        forbidden = "get_info" if provider != "yahoo" else "get_sec_company_profile"
        excluded = await client.call_tool(forbidden, {"ticker": "AAPL"})
        assert excluded.is_error
    assert transport.closed
    assert len(transport.urls) == (0 if provider == "yahoo" else 1)


def test_missing_dependency_preflight_reports_install_command_before_loading_any_service(monkeypatch):
    load_service = Mock(side_effect=AssertionError("Service loaded before dependency preflight"))
    monkeypatch.setattr("openmarkets.core.mcpserver.load_target", load_service)
    monkeypatch.setattr(
        "openmarkets.core.dependencies.find_spec", lambda name: None if name == "yfinance" else find_spec(name)
    )
    # The first module is satisfiable. No partial registration may occur before
    # discovering that the second module needs an absent provider dependency.
    with pytest.raises(MissingProviderDependencyError) as failure:
        create_mcp(Settings(modules="forex,stock", providers="wsj,yahoo"))
    assert "yahoo: yfinance" in str(failure.value)
    assert "Install with: pip install openmarkets." in str(failure.value)
    load_service.assert_not_called()


@pytest.mark.asyncio
async def test_all_providers_means_every_provider_whose_dependencies_are_installed(monkeypatch):
    monkeypatch.setattr(
        "openmarkets.core.dependencies.find_spec", lambda name: None if name == "yfinance" else find_spec(name)
    )
    server = create_mcp(Settings(modules="forex,stock"))
    assert server.provider_runtime.providers == {"wsj", "sec", "fred", "greenmarkets"}
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert "get_history" in names and "get_forex_quote" in names
    assert "get_info" not in names
    with pytest.raises(ValidationError, match="no tools in common"):
        Settings(modules="options")


@pytest.mark.asyncio
async def test_unselected_yahoo_dependency_is_not_checked_for_mixed_wsj_module(monkeypatch):
    def check_selected(name):
        assert name not in {"yfinance", "pandas", "numpy"}
        return find_spec(name)

    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", check_selected)
    server = create_mcp(Settings(modules="stock", providers="wsj"))
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == {"get_history"}


@pytest.mark.parametrize(
    "settings",
    [
        {"providers": ""},
        {"providers": "yaho"},
        {"providers": "all,wsj"},
        {"modules": ","},
        {"modules": "stocks"},
        {"modules": "sec", "providers": "wsj"},
    ],
)
def test_invalid_or_empty_tool_selections_fail_during_configuration(settings):
    with pytest.raises(ValidationError):
        Settings(**settings)
