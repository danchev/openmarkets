"""Workflow selection, public tool contracts, and bounded catalog sizes."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp import Client

from openmarkets.core.catalog import resolve_catalog
from openmarkets.core.config import Settings
from openmarkets.core.mcpserver import create_mcp, export_schema
from openmarkets.core.profiles import CURATED_PROFILES, ProfileSpec, profile_catalog
from openmarkets.core.registry import ServiceContribution, get_registry, load_target

MODULES = get_registry().modules

CONTRACT = json.loads((Path(__file__).parents[1] / "fixtures/tool_profiles.json").read_text())
PROVIDER_TOOLS = json.loads((Path(__file__).parents[1] / "fixtures/tool_providers.json").read_text())
CAPABILITIES = {
    name: {provider for provider, names in PROVIDER_TOOLS.items() if name in names}
    for names in PROVIDER_TOOLS.values()
    for name in names
}
ALIASES = {"minimal": "overview", "equities": "research", "quant": "portfolio"}


def module_tools(module):
    return {
        name
        for service in get_registry().module_services(module)
        for name in load_target(service.contribution.target)().tool_names()
    }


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
def test_module_profiles_publish_complete_specialist_surfaces(module):
    assert {tool["name"] for tool in schema_for(module)} == module_tools(module)


def test_full_profile_retains_every_tool():
    assert {tool["name"] for tool in schema_for("full")} == set(CAPABILITIES)
    assert set(profile_catalog()) == set(MODULES) | set(CONTRACT) | set(ALIASES) | {"full"}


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
        assert names == {name for name in module_tools("stock") if "yahoo" in CAPABILITIES[name]}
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


def test_dependency_preflight_checks_exactly_the_named_providers(monkeypatch):
    checked = Mock()
    monkeypatch.setattr("openmarkets.core.catalog.require_providers", checked)
    server = create_mcp(Settings(profile="overview", providers="wsj"))
    try:
        # Settings validation and server creation resolve the same selection.
        assert [call.args[0] for call in checked.call_args_list] == [{"wsj"}, {"wsj"}]
        assert {tool["name"] for tool in export_schema(server)} == {
            "get_history",
            "get_global_indices",
            "get_treasury_yield_curve",
        }
    finally:
        server.close()


def test_unknown_profile_tools_fail_during_configuration(monkeypatch):
    invalid = ProfileSpec({"stock": frozenset({"get_fast_info", "typo"})})
    monkeypatch.setattr("openmarkets.core.profiles.CURATED_PROFILES", {**CURATED_PROFILES, "overview": invalid})
    with pytest.raises(ValueError, match="Unknown tool in stock: typo"):
        Settings(profile="overview")
    misplaced = ProfileSpec({"markets": frozenset({"get_history"})})
    monkeypatch.setattr("openmarkets.core.profiles.CURATED_PROFILES", {**CURATED_PROFILES, "overview": misplaced})
    with pytest.raises(ValueError, match="get_history belongs to stock, not markets"):
        Settings(profile="overview")


def test_catalogs_and_nested_configuration_cannot_be_mutated():
    registry = get_registry()
    with pytest.raises(TypeError):
        registry.providers["yahoo"] = registry.providers["wsj"]  # pyright: ignore[reportIndexIssue]
    with pytest.raises(AttributeError):
        registry.providers["yahoo"].name = "other"
    with pytest.raises(TypeError):
        CURATED_PROFILES["overview"].tools["stock"] = None  # pyright: ignore[reportIndexIssue]
    with pytest.raises(TypeError):
        CURATED_PROFILES["overview"] = ProfileSpec({"stock": None})  # pyright: ignore[reportIndexIssue]
    with pytest.raises(TypeError):
        profile_catalog()["full"] = ProfileSpec({"stock": None})  # pyright: ignore[reportIndexIssue]


def test_profiles_naming_unregistered_modules_fail_during_configuration(monkeypatch):
    monkeypatch.setattr(
        "openmarkets.core.profiles.CURATED_PROFILES", {**CURATED_PROFILES, "overview": ProfileSpec({"typo": None})}
    )
    with pytest.raises(ValueError, match="Unknown profile modules: typo"):
        Settings(profile="overview")


def test_full_selection_follows_the_module_catalog():
    assert resolve_catalog("full").modules == tuple(MODULES)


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
    from openmarkets.core.registry import CORE_SERVICES, Registry

    history = next(service for service in CORE_SERVICES if service.module == "stock")
    drifted = ServiceContribution(history.module, history.target, tools=(*history.tools, "typo"), port=history.port)
    registry = Registry(
        get_registry().providers.values(),
        core_services=[drifted if service is history else service for service in CORE_SERVICES],
    )
    monkeypatch.setattr("openmarkets.core.mcpserver.get_registry", lambda: registry)
    register = Mock()
    monkeypatch.setattr("openmarkets.providers.yahoo.services.stock.StockService.register_tool_methods", register)
    with pytest.raises(RuntimeError, match="registration failed") as caught:
        create_mcp(Settings(profile="stock"))
    assert "typo" in str(caught.value.__cause__)
    register.assert_not_called()


@pytest.mark.asyncio
async def test_default_dispatch_preserves_the_full_catalog():
    server = create_mcp(Settings())
    async with Client(server) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == set(CAPABILITIES)


def test_providers_skipped_for_missing_dependencies_are_reported(monkeypatch, caplog):
    from importlib.util import find_spec

    monkeypatch.setattr(
        "openmarkets.core.dependencies.find_spec", lambda name: None if name == "yfinance" else find_spec(name)
    )
    missing = "Missing provider dependencies (yahoo: yfinance). Install with: pip install openmarkets."
    with caplog.at_level("WARNING", logger="openmarkets.core.mcpserver"):
        create_mcp(Settings()).close()
    (record,) = [record for record in caplog.records if record.levelname == "WARNING"]
    assert missing in record.getMessage()
    with pytest.raises(ValueError, match="no tools in common") as error:
        Settings(profile="portfolio")
    assert missing in str(error.value)
    # An operator who named the providers chose to leave the others out.
    caplog.clear()
    with caplog.at_level("WARNING", logger="openmarkets.core.mcpserver"):
        create_mcp(Settings(providers="sec,fred")).close()
    assert not caplog.records


def test_a_complete_installation_reports_no_skipped_provider(caplog):
    with caplog.at_level("WARNING", logger="openmarkets.core.mcpserver"):
        create_mcp(Settings()).close()
    assert not caplog.records
