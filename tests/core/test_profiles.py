"""Workflow selection, public tool contracts, and bounded catalog sizes."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp import Client

from openmarkets.core.config import Settings
from openmarkets.core.mcpserver import create_mcp, export_schema
from openmarkets.core.profiles import (
    MODULES,
    PROFILES,
    TOOL_CAPABILITIES,
    ProfileSpec,
    ToolCapability,
    load_service,
    select_surface,
)

CONTRACT = json.loads((Path(__file__).parents[1] / "fixtures/tool_profiles.json").read_text())
PROVIDER_TOOLS = json.loads((Path(__file__).parents[1] / "fixtures/tool_providers.json").read_text())
CAPABILITIES = {
    name: {provider for provider, names in PROVIDER_TOOLS.items() if name in names}
    for names in PROVIDER_TOOLS.values()
    for name in names
}
ALIASES = {"minimal": "overview", "equities": "research", "quant": "portfolio"}


def schema_for(profile):
    server = create_mcp(Settings(profile=profile))
    try:
        return export_schema(server)
    finally:
        server.close()


@pytest.mark.parametrize("profile", [*CONTRACT, *ALIASES])
def test_workflow_tool_sets_match_independent_contract(profile):
    names = [tool["name"] for tool in schema_for(profile)]
    expected = CONTRACT[ALIASES.get(profile, profile)]
    assert len(names) == len(set(names))
    assert set(names) == set(expected)


@pytest.mark.parametrize("module", list(MODULES))
def test_module_profiles_publish_complete_specialist_surfaces(module, monkeypatch):
    monkeypatch.setenv("ASSETFEED_API_KEY", "test-key-not-real")  # opt-in module
    assert {tool["name"] for tool in schema_for(module)} == set(load_service(module)().tool_names())


def test_full_profile_retains_every_tool():
    assert {tool["name"] for tool in schema_for("full")} == set(CAPABILITIES)
    assert set(PROFILES) == set(MODULES) | set(CONTRACT) | set(ALIASES) | {"full"}


@pytest.mark.parametrize("profile", list(CONTRACT))
@pytest.mark.parametrize("provider", sorted(PROVIDER_TOOLS))
def test_providers_filter_the_workflow_instead_of_expanding_it(profile, provider):
    expected = {name for name in CONTRACT[profile] if provider in CAPABILITIES[name]}
    if not expected:
        with pytest.raises(ValueError, match="no tools in common"):
            Settings(profile=profile, providers=provider)
        return
    server = create_mcp(Settings(profile=profile, providers=provider))
    try:
        assert {tool["name"] for tool in export_schema(server)} == expected
    finally:
        server.close()


def test_explicit_modules_replace_workflow_allowlists():
    server = create_mcp(Settings(profile="overview", modules=" stock,stock ", providers="yahoo"))
    try:
        names = {tool["name"] for tool in export_schema(server)}
        assert names == {name for name in load_service("stock")().tool_names() if "yahoo" in CAPABILITIES[name]}
        assert "get_info" in names
    finally:
        server.close()


@pytest.mark.asyncio
async def test_overview_dispatch_excludes_full_detail_and_specialist_tools():
    server = create_mcp(Settings(profile="overview"))
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == set(CONTRACT["overview"])
        for name in ("get_info", "get_full_financials", "get_option_chain", "get_sec_recent_filings"):
            result = await client.call_tool(name, {"ticker": "AAPL"})
            assert result.is_error


def test_workflow_preflight_checks_only_the_selected_tools_providers(monkeypatch):
    checked = Mock()
    monkeypatch.setattr("openmarkets.core.mcpserver.require_providers", checked)
    server = create_mcp(Settings(profile="overview", providers="wsj"))
    try:
        checked.assert_called_once_with({"wsj"})
        assert {tool["name"] for tool in export_schema(server)} == {
            "get_history",
            "get_global_indices",
            "get_treasury_yield_curve",
        }
    finally:
        server.close()


def test_unknown_profile_tools_fail_before_any_publication(monkeypatch):
    invalid = ProfileSpec({"stock": frozenset({"get_fast_info", "typo"})})
    monkeypatch.setattr("openmarkets.core.profiles.PROFILES", {**PROFILES, "overview": invalid})
    register = Mock()
    monkeypatch.setattr("openmarkets.services.stock.StockService.register_tool_methods", register)
    with pytest.raises(RuntimeError, match="registration failed") as caught:
        create_mcp(Settings(profile="overview"))
    assert "typo" in str(caught.value.__cause__)
    register.assert_not_called()


def test_catalogs_and_nested_configuration_cannot_be_mutated():
    with pytest.raises(TypeError):
        MODULES["stock"] = MODULES["crypto"]
    with pytest.raises(TypeError):
        TOOL_CAPABILITIES["get_history"] = ToolCapability("stock", ("wsj",))
    with pytest.raises(TypeError):
        PROFILES["overview"].tools["stock"] = None
    with pytest.raises(TypeError):
        PROFILES["overview"] = ProfileSpec({"stock": None})
    with pytest.raises(ValueError, match="Unknown profile modules"):
        ProfileSpec({"typo": None})


def test_full_selection_follows_the_module_catalog():
    assert tuple(item.name for item in select_surface("full")) == tuple(MODULES)


@pytest.mark.parametrize(
    "profile,input_budget,catalog_budget",
    [
        ("overview", 8500, 35000),
        ("research", 10000, 35000),
        ("trading", 12000, 30000),
        ("macro", 20000, 60000),
        ("portfolio", 14000, 55000),
    ],
)
def test_workflow_catalog_sizes_stay_within_reviewed_budgets(profile, input_budget, catalog_budget):
    # UTF-8 JSON byte budgets need no tokenizer dependency. These are catalog
    # sizes, not promises about a client's model context or response payloads.
    tools = schema_for(profile)
    inputs = [{k: v for k, v in tool.items() if k in {"name", "description", "inputSchema"}} for tool in tools]

    def size(value):
        return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())

    assert size(inputs) <= input_budget, (profile, size(inputs), input_budget)
    assert size(tools) <= catalog_budget, (profile, size(tools), catalog_budget)


def test_unknown_provider_override_is_rejected_before_publication(monkeypatch):
    monkeypatch.setattr(
        "openmarkets.core.mcpserver.TOOL_CAPABILITIES", {**TOOL_CAPABILITIES, "typo": ToolCapability("stock", ("wsj",))}
    )
    register = Mock()
    monkeypatch.setattr("openmarkets.services.stock.StockService.register_tool_methods", register)
    with pytest.raises(RuntimeError, match="registration failed") as caught:
        create_mcp(Settings(profile="stock"))
    assert "typo" in str(caught.value.__cause__)
    register.assert_not_called()


@pytest.mark.asyncio
async def test_default_dispatch_preserves_the_full_catalog():
    server = create_mcp(Settings())
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == set(CAPABILITIES)
