"""Research context is useful, configuration-aware, and performs no provider I/O."""

import json

import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.shared.exceptions import MCPError

from openmarkets.core.catalog import resolve_catalog
from openmarkets.core.config import Settings
from openmarkets.core.mcpserver import create_mcp
from openmarkets.core.registry import (
    PRICE_HISTORY_PORT,
    ProviderPlugin,
    Registry,
    ServiceContribution,
    SourceContribution,
    get_registry,
)
from openmarkets.core.research_context import register_research_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("settings", "expected_prompts", "providers"),
    [
        (Settings(), {"company_research", "portfolio_review"}, {"yahoo", "wsj", "fred", "sec", "greenmarkets"}),
        (Settings(profile="overview"), {"company_research"}, {"yahoo", "wsj", "fred"}),
        (Settings(profile="sec"), set(), {"sec"}),
        (Settings(profile="full", providers="wsj"), set(), {"wsj"}),
    ],
)
async def test_context_respects_the_published_surface(monkeypatch, settings, expected_prompts, providers):
    def unexpected_request(*args, **kwargs):
        raise AssertionError("Research context must not fetch provider data")

    monkeypatch.setattr("curl_cffi.requests.Session.request", unexpected_request)
    server = create_mcp(settings)
    async with Client(server) as client:
        assert {p.name for p in (await client.list_prompts()).prompts} == expected_prompts
        resources = (await client.list_resources()).resources
        assert {str(r.uri) for r in resources} == {
            "openmarkets://reference/providers",
            "openmarkets://reference/data-conventions",
        }
        reference = await client.read_resource("openmarkets://reference/providers")
        assert reference.contents[0].mime_type == "application/json"
        data = json.loads(reference.contents[0].text)
        assert set(data["providers"]) == providers
        assert data["automatic_fallback"] is False
        for choices in data["tool_source_preferences"].values():
            assert set(choices) <= providers
        preferences = data["tool_source_preferences"]
        if "wsj" in providers:
            assert preferences["get_history"] == (["yahoo", "wsj"] if "yahoo" in providers else ["wsj"])
        conventions = await client.read_resource("openmarkets://reference/data-conventions")
        assert conventions.contents[0].mime_type == "text/markdown"
        assert "Missing observations are not zero" in conventions.contents[0].text
        assert not (await client.list_resource_templates()).resource_templates
        if "company_research" in expected_prompts:
            prompt = await client.get_prompt("company_research", {"ticker": "AAPL"})
            text = prompt.messages[0].content.text
            assert '"AAPL"' in text
            assert "get_curated_info" in text
            assert ("get_sec_recent_filings" in text) == (settings.profile == "full")
        if "portfolio_review" in expected_prompts:
            prompt = await client.get_prompt("portfolio_review", {"tickers": "AAPL,MSFT"})
            text = prompt.messages[0].content.text
            assert '"AAPL,MSFT"' in text
            assert "ask for them" in text
            assert "calculate_portfolio_risk_metrics" in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prompt", "arguments"),
    [
        ("company_research", {}),
        ("company_research", {"ticker": "   "}),
        ("portfolio_review", {}),
        ("portfolio_review", {"tickers": "   "}),
    ],
)
async def test_prompts_require_nonblank_identifiers(prompt, arguments):
    async with Client(create_mcp(Settings())) as client:
        with pytest.raises(MCPError):
            await client.get_prompt(prompt, arguments)


@pytest.mark.asyncio
async def test_context_is_isolated_between_server_instances():
    async with Client(create_mcp(Settings(profile="sec"))) as sec:
        async with Client(create_mcp(Settings(profile="portfolio"))) as portfolio:
            first = json.loads((await sec.read_resource("openmarkets://reference/providers")).contents[0].text)
            second = json.loads((await portfolio.read_resource("openmarkets://reference/providers")).contents[0].text)
            assert set(first["providers"]) == {"sec"}
            assert set(second["providers"]) == {"yahoo"}
            assert {p.name for p in (await portfolio.list_prompts()).prompts} == {"portfolio_review"}


@pytest.mark.asyncio
async def test_the_provider_reference_reads_the_catalog_it_is_given():
    """Providers and preferences come from this server's catalog, not from a process-wide table."""
    acme = ProviderPlugin(
        name="acme",
        description="Acme: delayed quotes.",
        services=(ServiceContribution("acme", "acme.service:Service", tools=("get_acme_quote",)),),
        sources=(SourceContribution(PRICE_HISTORY_PORT, "acme.history:Source", priority=500),),
    )
    registry = Registry([*get_registry().providers.values(), acme], third_party=["acme"])
    server = MCPServer("reference-test")
    register_research_context(server, resolve_catalog(modules="acme,stock", providers="acme,wsj", registry=registry))
    async with Client(server) as client:
        reference = await client.read_resource("openmarkets://reference/providers")
        data = json.loads(reference.contents[0].text)
        assert data["providers"] == {
            "acme": "Acme: delayed quotes.",
            "wsj": get_registry().providers["wsj"].description,
        }
        assert data["tool_source_preferences"] == {"get_history": ["acme", "wsj"]}
