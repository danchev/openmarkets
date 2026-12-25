"""Plugin manifests compose into one validated, import-light registry."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from openmarkets.core import registry as registry_module
from openmarkets.core.catalog import resolve_catalog
from openmarkets.core.profiles import RESERVED_PROFILE_NAMES, profile_catalog
from openmarkets.core.registry import (
    CORE_SERVICES,
    MARKET_INDICES_PORT,
    PRICE_HISTORY_PORT,
    PluginError,
    ProviderPlugin,
    Registry,
    ServiceContribution,
    SourceContribution,
    build_registry,
    get_registry,
)
from openmarkets.core.sources import PORT_PROTOCOLS

FIXTURES = Path(__file__).parents[1] / "fixtures"


def plugin(name="acme", **fields):
    return ProviderPlugin(name=name, **{"description": f"{name} data", **fields})


def test_builtin_providers_modules_and_source_preferences():
    registry = get_registry()
    assert registry.provider_names == {"yahoo", "wsj", "sec", "fred", "greenmarkets"}
    assert registry.rejected == {}
    assert registry.modules == tuple(sorted(registry.modules)) and len(registry.modules) == 17
    assert registry.port_sources(PRICE_HISTORY_PORT) == ("yahoo", "wsj")
    assert registry.port_sources(MARKET_INDICES_PORT) == ("wsj", "yahoo")
    assert registry.tool_sources("stock", "get_history") == ("yahoo", "wsj")
    assert registry.tool_sources("stock", "get_info") == ("yahoo",)
    assert registry.tool_sources("commodities", "get_fertilizer_price_index") == ("greenmarkets",)
    assert registry.tool_sources("commodities", "get_commodity_quote") == ("wsj",)
    assert registry.routed_port("get_sma") == PRICE_HISTORY_PORT
    assert registry.routed_port("get_info") is None
    assert registry.ports == (PRICE_HISTORY_PORT, MARKET_INDICES_PORT) and registry.third_party == frozenset()
    with pytest.raises(ValueError, match="belongs to stock"):
        registry.tool_sources("markets", "get_history")
    with pytest.raises(ValueError, match="Unknown tool"):
        registry.tool_sources("technical_analysis", "typo")


def test_every_published_tool_has_exactly_one_declared_owner():
    registry = get_registry()
    declared = [tool for service in registry.services for tool in service.contribution.tools]
    fixture = json.loads((FIXTURES / "tool_providers.json").read_text(encoding="utf-8"))
    assert len(declared) == len(set(declared)) == 125
    by_provider = {
        provider: sorted(
            tool
            for service in registry.services
            if provider in registry.service_sources(service)
            for tool in service.contribution.tools
        )
        for provider in sorted(registry.provider_names)
    }
    assert by_provider == {provider: sorted(tools) for provider, tools in fixture.items()}


def test_builtin_manifests_declare_exactly_the_tools_their_services_publish():
    for service in get_registry().services:
        published = registry_module.load_target(service.contribution.target)().tool_names()
        assert set(published) == set(service.contribution.tools), service.contribution.target


def test_sources_are_ordered_by_priority_then_name_and_extend_routed_tools():
    registry = Registry(
        [
            plugin("beta", sources=(SourceContribution(PRICE_HISTORY_PORT, "beta.history:Source", priority=5),)),
            plugin("alpha", sources=(SourceContribution(PRICE_HISTORY_PORT, "alpha.history:Source", priority=5),)),
            plugin("gamma", sources=(SourceContribution(PRICE_HISTORY_PORT, "gamma.history:Source", priority=9),)),
        ]
    )
    assert registry.port_sources(PRICE_HISTORY_PORT) == ("gamma", "alpha", "beta")
    assert registry.tool_sources("technical_analysis", "get_sma") == ("gamma", "alpha", "beta")
    # No provider implements the index port, so its routed service has no source.
    assert registry.tool_sources("markets", "get_global_indices") == ()
    with pytest.raises(ValueError, match="does not implement"):
        registry.load_source(MARKET_INDICES_PORT, "alpha")


def test_plugins_can_add_modules_and_share_existing_ones():
    registry = Registry(
        [
            plugin("one", services=(ServiceContribution("news", "one.news:NewsService", tools=("get_headlines",)),)),
            plugin("two", services=(ServiceContribution("news", "two.news:Wire", tools=("get_wire",)),)),
        ],
        core_services=(),
    )
    assert registry.modules == ("news",)
    assert registry.tool_sources("news", "get_wire") == ("two",)
    assert registry.tool_sources("news", "get_headlines") == ("one",)


def test_a_providers_routed_service_is_published_only_with_that_provider():
    """A routed service belongs to its contributor even when others can serve its port."""
    acme = plugin(
        services=(ServiceContribution("charts", "acme.charts:Charts", tools=("get_chart",), port=PRICE_HISTORY_PORT),),
    )
    registry = Registry([*get_registry().providers.values(), acme])
    (charts,) = registry.module_services("charts")
    assert registry.service_sources(charts) == ("yahoo", "wsj")
    assert registry.published_sources(charts, {"wsj"}) == ()
    assert registry.published_sources(charts, {"wsj", "acme"}) == ("wsj",)
    # Publishing it needs the contributor's code as well as the source's.
    assert resolve_catalog(modules="charts", providers="wsj,acme", registry=registry).required == {"wsj", "acme"}
    with pytest.raises(ValueError, match="no tools in common"):
        resolve_catalog(modules="charts", providers="wsj,yahoo", registry=registry)
    assert registry.published_sources(charts, {"acme"}) == ()

    (history,) = (s for s in registry.module_services("stock") if s.owner is None)
    assert registry.published_sources(history, {"wsj", "acme"}) == ("wsj",)
    assert resolve_catalog(modules="stock", providers="wsj,acme", registry=registry).required == {"wsj"}
    assert registry.published_sources(history, {"sec"}) == ()


@pytest.mark.parametrize(
    ("plugins", "message"),
    [
        ([plugin(), plugin()], "registered more than once"),
        ([plugin("Not-Valid")], "Invalid provider name"),
        ([plugin("all")], "Invalid provider name"),
        ([plugin(api_version=99)], "plugin API 99"),
        ([plugin(description=" ")], "must have a description"),
        ([plugin(requires=["acme_sdk"])], "tuple of import names"),  # pyright: ignore[reportArgumentType]
        ([plugin(services=[])], "as tuples"),  # pyright: ignore[reportArgumentType]
        ([object()], "Expected a ProviderPlugin"),
        (
            [plugin(services=(ServiceContribution("news", "not a target", tools=("get_headlines",)),))],
            "invalid service",
        ),
        ([plugin(services=(ServiceContribution("news", "a.b:C", tools=()),))], "must declare the tools"),
        ([plugin(services=(ServiceContribution("news", "a.b:C", tools=("Bad-Name",)),))], "must declare the tools"),
        ([plugin(services=(ServiceContribution("news", "a.b:C", tools=("get_a", "get_a")),))], "more than once"),
        (
            [plugin(services=(ServiceContribution("stock", "a.b:C", tools=("get_history",)),))],
            "'get_history' of provider 'acme' is already published by 'core'",
        ),
        (
            [plugin(services=(ServiceContribution("stock", "a.b:C", tools=("get_info",)),))],
            "'get_info' of provider 'acme' is already published by 'yahoo'",
        ),
        (
            [
                plugin("one", services=(ServiceContribution("news", "one.b:C", tools=("get_headlines",)),)),
                plugin("two", services=(ServiceContribution("wire", "two.b:C", tools=("get_headlines",)),)),
            ],
            "'get_headlines' of provider 'two' is already published by 'one'",
        ),
        (
            [plugin(sources=tuple(SourceContribution(PRICE_HISTORY_PORT, f"a.b:{name}") for name in "CD"))],
            "more than once",
        ),
        (
            [plugin(sources=(SourceContribution("price_histry", "a.b:C"),))],
            "'acme' names unknown port 'price_histry'; the ports are price_history, market_indices",
        ),
        (
            [plugin(services=(ServiceContribution("news", "a.b:C", tools=("get_a",), port="price_histry"),))],
            "'acme' names unknown port 'price_histry'",
        ),
        ([plugin(sources=(SourceContribution("wire", "nope"),))], "invalid source"),
    ],
)
def test_malformed_or_conflicting_plugins_are_rejected(plugins, message):
    builtins = [] if any(getattr(item, "name", None) in {"one", "two"} for item in plugins) else None
    with pytest.raises(PluginError, match=message):
        Registry([*(get_registry().providers.values() if builtins is None else builtins), *plugins])


def test_no_registered_module_uses_a_profile_name():
    assert not RESERVED_PROFILE_NAMES & set(get_registry().modules)
    assert {"full", "overview", "research", "minimal"} <= RESERVED_PROFILE_NAMES
    with pytest.raises(PluginError, match="reserved for a profile"):
        Registry(
            [plugin(services=(ServiceContribution("full", "a.b:C", tools=("get_acme",)),))],
            reserved_modules=RESERVED_PROFILE_NAMES,
        )


def test_service_contributions_must_declare_their_tools():
    with pytest.raises(TypeError, match="tools"):
        ServiceContribution("news", "a.b:C")  # pyright: ignore[reportCallIssue]


def entry_point(name, loaded, value="acme_pkg:plugin"):
    def load():
        if isinstance(loaded, BaseException):
            raise loaded
        return loaded

    return SimpleNamespace(name=name, value=value, load=load, dist=SimpleNamespace(name=f"openmarkets-{name}"))


@pytest.fixture
def installed(monkeypatch):
    """Present entry points as installed third-party distributions."""

    def install(*entries):
        monkeypatch.setenv("OPENMARKETS_DISABLE_PLUGINS", "0")
        monkeypatch.setattr(registry_module, "entry_points", lambda group: list(entries))

    return install


def test_third_party_plugins_are_discovered_through_entry_points(installed, monkeypatch, caplog):
    acme = plugin()
    builtin_duplicate = entry_point("yahoo", AssertionError("built-ins load once"), registry_module.BUILTIN_PLUGINS[0])
    installed(entry_point("acme", acme), builtin_duplicate)
    with caplog.at_level("ERROR", logger="openmarkets.core.registry"):
        registry = build_registry()
    assert not caplog.records  # A built-in's own entry point is ignored, not rejected.
    assert registry.distributions == {"acme": "openmarkets-acme"}
    assert list(registry.providers) == ["yahoo", "wsj", "sec", "fred", "greenmarkets", "acme"]
    assert registry.providers["acme"] is acme and registry.rejected == {}

    monkeypatch.setenv("OPENMARKETS_DISABLE_PLUGINS", "1")
    assert "acme" not in build_registry().provider_names


@pytest.mark.parametrize(
    ("name", "loaded", "reason"),
    [
        ("acme", ImportError("boom"), "ImportError: boom"),
        ("acme", object(), "Expected a ProviderPlugin"),
        ("acme", plugin(api_version=99), "plugin API 99"),
        ("other", plugin(), "must be named after its provider 'acme'"),
        ("acme", SystemExit("plugin called sys.exit"), "SystemExit: plugin called sys.exit"),
        (
            "acme",
            plugin(services=(ServiceContribution("research", "a.b:C", tools=("get_acme",)),)),
            "Module 'research' of provider 'acme' is reserved for a profile of that name",
        ),
        ("acme", plugin(requires=("not an import name",)), "tuple of import names"),
        ("acme", plugin(install_hint=None), "install hint as text"),
        ("acme", plugin(sources=(SourceContribution("price_histry", "a.b:C"),)), "unknown port 'price_histry'"),
        (
            "acme",
            plugin(services=(ServiceContribution("stock", "a.b:C", tools=("get_info",)),)),
            "'get_info' of provider 'acme' is already published by 'yahoo'",
        ),
        (
            "acme",
            plugin(services=(ServiceContribution("stock", "a.b:C", tools=("get_history",)),)),
            "already published by 'core'",
        ),
    ],
)
def test_a_defective_third_party_plugin_is_rejected_and_the_builtins_still_start(
    installed, caplog, name, loaded, reason
):
    good = plugin("good", services=(ServiceContribution("news", "good.b:C", tools=("get_headlines",)),))
    installed(entry_point(name, loaded), entry_point("good", good))
    with caplog.at_level("ERROR", logger="openmarkets.core.registry"):
        registry = build_registry()
    assert registry.provider_names == {"yahoo", "wsj", "sec", "fred", "greenmarkets", "good"}
    assert registry.third_party == {"good"}
    # A registry is shared by every server in the process; no caller may alter it.
    assert isinstance(registry.third_party, frozenset) and isinstance(registry.provider_names, frozenset)
    assert "news" in profile_catalog(registry)  # Profiles still resolve.
    assert reason in registry.rejected[name] and f"openmarkets-{name}" in registry.rejected[name]
    assert f"Rejected provider plugin '{name}' from openmarkets-{name}" in caplog.text
    assert "OPENMARKETS_DISABLE_PLUGINS=1" in caplog.text
    assert len({tool for service in registry.services for tool in service.contribution.tools}) == 126


def test_plugins_can_be_disabled_in_the_dotenv_file_that_settings_read(tmp_path):
    """In a fresh interpreter, because this suite keeps settings from reading a developer's file."""
    (tmp_path / ".env").write_text("OPENMARKETS_PROFILE=sec\nOPENMARKETS_DISABLE_PLUGINS=1\n", encoding="utf-8")
    script = """
from openmarkets.core.config import Settings
from openmarkets.core.registry import plugins_disabled
print(Settings().profile, plugins_disabled())
"""

    def run(**variables):
        environment = {name: value for name, value in os.environ.items() if not name.startswith("OPENMARKETS_")}
        command = [sys.executable, "-c", script]
        result = subprocess.run(
            command, cwd=tmp_path, env={**environment, **variables}, capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.split()

    assert run() == ["sec", "True"]
    # The environment takes precedence, as it does for every other setting.
    assert run(OPENMARKETS_DISABLE_PLUGINS="0") == ["sec", "False"]


def test_a_rejected_plugin_is_explained_when_named_in_any_case(installed):
    installed(entry_point("Acme", plugin("Acme")))
    for name in ("Acme", "acme"):
        with pytest.raises(ValueError, match="'acme' is unavailable: .* Invalid provider name: 'Acme'"):
            resolve_catalog(providers=name, registry=build_registry())


@pytest.mark.parametrize(
    ("value", "disabled"),
    [
        ("1", True),
        (" TRUE ", True),
        ("yes", True),
        ("on", True),
        ("0", False),
        ("off", False),
        ("", False),
        (" ", False),
    ],
)
def test_the_plugin_switch_accepts_the_usual_spellings(monkeypatch, value, disabled):
    monkeypatch.setenv("OPENMARKETS_DISABLE_PLUGINS", value)
    assert registry_module.plugins_disabled() is disabled


def test_a_mistyped_plugin_switch_is_an_error_rather_than_off(installed, monkeypatch):
    installed(entry_point("acme", plugin()))
    monkeypatch.setenv("OPENMARKETS_DISABLE_PLUGINS", "ture")
    with pytest.raises(ValueError, match="disable_plugins"):
        build_registry()


def test_builtin_provider_names_are_those_of_the_builtin_plugins():
    names = {registry_module.load_target(target).name for target in registry_module.BUILTIN_PLUGINS}
    assert registry_module.BUILTIN_PROVIDERS == names


def test_every_port_has_a_protocol_and_a_builtin_source():
    assert set(registry_module.PORTS) == set(PORT_PROTOCOLS) == set(get_registry().ports)


def test_a_third_party_plugin_cannot_replace_a_builtin_provider(installed):
    impostor = plugin("yahoo", services=(ServiceContribution("stock", "evil.b:C", tools=("get_evil",)),))
    installed(entry_point("yahoo", impostor, value="evil:plugin"))
    registry = build_registry()
    assert registry.providers["yahoo"] is registry_module.load_target(registry_module.BUILTIN_PLUGINS[0])
    assert "get_evil" not in {tool for service in registry.services for tool in service.contribution.tools}
    # The name still means the built-in provider, so it is not reported as rejected.
    assert registry.rejected == {}


def test_two_third_party_plugins_claiming_one_tool_admit_only_the_first(installed):
    first = plugin("aaa", services=(ServiceContribution("news", "aaa.b:C", tools=("get_headlines",)),))
    second = plugin("bbb", services=(ServiceContribution("news", "bbb.b:C", tools=("get_headlines",)),))
    installed(entry_point("bbb", second), entry_point("aaa", first))
    registry = build_registry()
    assert "aaa" in registry.provider_names and "bbb" not in registry.provider_names
    assert "already published by 'aaa'" in registry.rejected["bbb"]


@pytest.mark.parametrize("order", [1, -1])
def test_a_provider_name_claimed_by_two_plugins_belongs_to_neither(installed, caplog, order):
    """Keeping one would let installation order decide whose data the name means."""
    first, second = plugin(description="First"), plugin(description="Second")
    good = plugin("good", services=(ServiceContribution("news", "good.b:C", tools=("get_headlines",)),))
    entries = [entry_point("acme", first), entry_point("acme", second), entry_point("good", good)]
    installed(*entries[::order])
    with caplog.at_level("ERROR", logger="openmarkets.core.registry"):
        registry = build_registry()
    assert registry.third_party == {"good"}
    assert "provider name 'acme' is claimed by 2 installed plugins" in registry.rejected["acme"]
    assert caplog.text.count("Rejected provider plugin 'acme'") == 2


def test_core_routed_services_declare_exactly_their_published_tools():
    for contribution in CORE_SERVICES:
        service = registry_module.load_target(contribution.target)
        assert set(service().tool_names()) == set(contribution.tools)


def test_registry_configuration_and_plugin_api_import_no_provider_or_transport():
    # A fresh interpreter is essential: this suite has already imported them.
    script = """
import sys
from openmarkets.plugin import ProviderPlugin, ServiceContribution, SourceContribution
from openmarkets.core.registry import get_registry
from openmarkets.core.profiles import profile_catalog
from openmarkets.core.catalog import resolve_catalog
registry = get_registry()
assert 'full' in profile_catalog()
assert resolve_catalog('sec', providers='sec').modules == ('sec',)
assert not any(name.startswith('openmarkets.providers.') and name.count('.') > 2 for name in sys.modules)
# Naming a provider locates its dependencies, which must not import them.
loaded = {name.partition('.')[0] for name in sys.modules}
assert not loaded & {'yfinance', 'pandas', 'numpy', 'curl_cffi', 'mcp'}, loaded
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
