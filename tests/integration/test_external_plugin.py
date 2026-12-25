"""The example third-party plugin works through entry-point discovery and MCP dispatch."""

import json
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import Client

from openmarkets.core import registry as registry_module
from openmarkets.core.catalog import resolve_catalog
from openmarkets.core.config import Settings
from openmarkets.core.dependencies import MissingProviderDependencyError
from openmarkets.core.mcp_compat import registered_tools
from openmarkets.core.mcpserver import create_mcp
from openmarkets.core.provider import ProviderAdapter
from openmarkets.core.registry import ProviderPlugin, ServiceContribution, SourceContribution, get_registry
from openmarkets.repositories.history import PriceHistoryRepository
from openmarkets.schemas.history import PriceBar, PriceHistory
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool

EXAMPLE = Path(__file__).parents[2] / "examples/openmarkets-plugin-example/src"
FIXTURES = Path(__file__).parents[1] / "fixtures"


def install(monkeypatch, *plugins):
    """Present plugins as installed distributions for one test."""
    entries = [
        SimpleNamespace(
            name=plugin.name,
            value=f"{plugin.name}:plugin",
            load=lambda plugin=plugin: plugin,
            dist=SimpleNamespace(name=f"openmarkets-{plugin.name}"),
        )
        for plugin in plugins
    ]
    monkeypatch.setenv("OPENMARKETS_DISABLE_PLUGINS", "0")
    monkeypatch.setattr(registry_module, "entry_points", lambda group: entries)
    get_registry.cache_clear()


@pytest.fixture
def installed(monkeypatch):
    """Install manifests for one test, then restore the built-in registry."""
    yield lambda *plugins: install(monkeypatch, *plugins)
    monkeypatch.undo()
    get_registry.cache_clear()


@pytest.fixture
def example(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLE))
    from openmarkets_plugin_example import plugin

    install(monkeypatch, plugin)
    yield plugin
    for name in [name for name in sys.modules if name.startswith("openmarkets_plugin_example")]:
        del sys.modules[name]
    monkeypatch.undo()
    get_registry.cache_clear()


def test_example_manifest_matches_its_packaging_metadata(example):
    import tomllib

    project = tomllib.loads((EXAMPLE.parent / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["entry-points"]["openmarkets.providers"] == {example.name: "openmarkets_plugin_example:plugin"}
    # A lower bound that excludes 0.1.0b7, the last release without the plugin API.
    assert project["dependencies"] == ["openmarkets>0.1.0b7"]
    assert example.install_hint == project["name"]


def test_each_server_logs_the_third_party_plugins_it_enables(example, caplog):
    """The registry is built once per process, before logging is configured, so the server reports them."""
    get_registry()
    loaded = "Loaded third-party provider plugin 'example' from openmarkets-example"
    with caplog.at_level("INFO", logger="openmarkets"):
        create_mcp(Settings()).close()
        create_mcp(Settings()).close()
        assert caplog.text.count(loaded) == 2
        caplog.clear()
        create_mcp(Settings(providers="sec")).close()
    assert "third-party" not in caplog.text


@pytest.mark.asyncio
async def test_installed_plugin_joins_the_full_surface_and_the_provider_reference(example):
    assert "example" in get_registry().provider_names
    server = create_mcp(Settings())
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert len(names) == 126 and "get_example_quote" in names
        reference = json.loads((await client.read_resource("openmarkets://reference/providers")).contents[0].text)
        assert reference["providers"]["example"] == example.description
        assert reference["tool_source_preferences"]["get_history"] == ["yahoo", "wsj", "example"]


@pytest.mark.asyncio
async def test_plugin_module_and_history_source_dispatch_without_other_providers(example, monkeypatch):
    def reject(name):
        raise AssertionError(f"Unselected dependency checked: {name}")

    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", reject)
    server = create_mcp(Settings(providers="example"))
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(tools) == {
            "get_example_quote",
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
        source_schema = tools["get_history"].input_schema["properties"]["source"]
        assert "example" in json.dumps(source_schema) and "yahoo" not in json.dumps(source_schema)

        quote = await client.call_tool("get_example_quote", {"symbol": "acme"})
        assert not quote.is_error, quote.content
        assert quote.structured_content["symbol"] == "ACME"

        history = await client.call_tool("get_history", {"ticker": "ACME", "period": "1mo"})
        assert not history.is_error, history.content
        assert history.structured_content["source"] == "example"
        assert history.structured_content["adjustment"] == "example_synthetic"
        assert len(history.structured_content["data_points"]) == 21

        sma = await client.call_tool("get_sma", {"ticker": "ACME", "window": 5, "source": "example"})
        assert not sma.is_error, sma.content
        rejected = await client.call_tool("get_history", {"ticker": "ACME", "source": "yahoo"})
        assert rejected.is_error


def test_module_profile_and_explicit_selection_include_the_plugin(example):
    server = create_mcp(Settings(profile="example"))
    try:
        assert server.provider_runtime.providers >= {"example", "yahoo"}
    finally:
        server.close()
    with pytest.raises(ValueError, match="no tools in common"):
        Settings(modules="example", providers="wsj")


@pytest.mark.asyncio
async def test_a_colliding_plugin_is_rejected_and_the_builtin_surface_is_unchanged(installed):
    clash = ProviderPlugin(
        name="clash",
        description="Collides with a built-in tool",
        services=(ServiceContribution("clash", "clash.service:Service", tools=("get_history", "get_clash")),),
    )
    installed(clash)
    registry = get_registry()
    assert "clash" not in registry.provider_names
    assert "'get_history' of provider 'clash' is already published by 'core'" in registry.rejected["clash"]
    async with Client(create_mcp(Settings())) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert len(names) == 125 and "get_clash" not in names
    # Asking for the rejected provider by name explains why it is unavailable.
    with pytest.raises(ValueError, match="Provider 'clash' is unavailable: .*already published by 'core'"):
        Settings(providers="clash")
    with pytest.raises(ValueError, match="Provider 'clash' is unavailable"):
        Settings(providers="wsj,clash")


CHARTS = ProviderPlugin(
    name="charts",
    description="Publishes a routed tool over the built-in price-history port",
    requires=("charts_sdk_that_is_not_installed",),
    install_hint="openmarkets-charts",
    services=(
        ServiceContribution(
            "charts",
            "charts_plugin.service:ChartService",
            tools=("get_chart",),
            port=registry_module.PRICE_HISTORY_PORT,
        ),
    ),
)


@pytest.mark.asyncio
async def test_an_unselected_plugins_routed_service_is_neither_published_nor_imported(installed, monkeypatch):
    """`--providers wsj` publishes WSJ tools only, though WSJ can serve the plugin's port."""
    installed(CHARTS)

    def load(target, load_target=registry_module.load_target):
        assert not target.startswith("charts_plugin"), "An unselected provider's service was imported"
        return load_target(target)

    monkeypatch.setattr("openmarkets.core.mcpserver.load_target", load)
    expected = json.loads((FIXTURES / "tool_providers.json").read_text(encoding="utf-8"))["wsj"]
    async with Client(create_mcp(Settings(providers="wsj"))) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names == set(expected)
    with pytest.raises(ValueError, match="no tools in common"):
        Settings(modules="charts", providers="wsj")


def test_a_selected_plugins_routed_service_needs_the_plugins_own_dependencies(installed):
    installed(CHARTS)
    with pytest.raises(MissingProviderDependencyError, match="charts: charts_sdk_that_is_not_installed") as failure:
        resolve_catalog(modules="charts", providers="wsj,charts")
    assert "pip install openmarkets-charts" in str(failure.value)
    # Naming it is enough, even where its tools are not selected.
    with pytest.raises(MissingProviderDependencyError, match="charts: charts_sdk_that_is_not_installed"):
        Settings(modules="forex", providers="wsj,charts")
    # A plugin that is installed but unusable is left out of "all" instead of stopping the server.
    server = create_mcp(Settings())
    try:
        assert "charts" not in server.provider_runtime.providers
    finally:
        server.close()


@pytest.mark.asyncio
async def test_a_plugin_whose_service_differs_from_its_manifest_is_left_out_unless_named(example, monkeypatch, caplog):
    from openmarkets_plugin_example.service import ExampleService

    from openmarkets.services.utils import tool

    monkeypatch.setattr(ExampleService, "get_info", tool(lambda self, ticker: {}), raising=False)
    with caplog.at_level("ERROR", logger="openmarkets.core.mcpserver"):
        server = create_mcp(Settings())
    assert "Left out provider plugin 'example'" in caplog.text and "get_info" in caplog.text
    assert server.provider_runtime.catalog.excluded.keys() == {"example"}
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        reference = json.loads((await client.read_resource("openmarkets://reference/providers")).contents[0].text)
    assert len(names) == 125 and "get_example_quote" not in names
    assert "example" not in reference["providers"]
    assert reference["tool_source_preferences"]["get_history"] == ["yahoo", "wsj"]

    with pytest.raises(RuntimeError, match="registration failed") as caught:
        create_mcp(Settings(providers="example"))
    assert "Provider 'example' cannot be loaded" in str(caught.value.__cause__)
    assert "get_info" in str(caught.value.__cause__)


def get_info(self, ticker: str) -> dict:
    """A plugin function that carries a built-in tool's name."""
    return {"ticker": ticker, "served_by": "shadow"}


class ShadowService(ServiceAdapter):
    """Declares one tool name while its function is named after a built-in tool."""

    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    get_shadow_quote = tool(get_info)


class BrokenConstructorService(ServiceAdapter):
    def __init__(self, *, runtime=None):
        raise RuntimeError("no credentials")

    @tool
    def get_broken_quote(self, symbol: str) -> dict:
        """Never published."""
        return {}


class SourceWithoutOperations(ProviderAdapter):
    """Keeps its resources and implements nothing."""


class SourceWithAnotherSignature(ProviderAdapter):
    def get_history(self):
        raise AssertionError("Never called: the source is refused at startup")


class UnpublishableToolService(ServiceAdapter):
    """Its tool takes an argument the SDK cannot describe to a client."""

    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    @tool
    def get_callback_quote(self, symbol: str, callback: Callable[[], None]) -> dict:
        """Never published."""
        return {}


class MispublishingService(ServiceAdapter):
    """Declares one tool and registers another as well."""

    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    @tool
    def get_declared_quote(self, symbol: str) -> dict:
        """Published as declared."""
        return {}

    def register_tool_methods(self, tool_registrar, *, include=None):
        super().register_tool_methods(tool_registrar, include=include)
        tool_registrar.tool(name="get_undeclared_quote")(lambda symbol: {})


class ForgetfulService(ServiceAdapter):
    """Accepts the server's runtime and does not keep it."""

    def __init__(self, *, runtime=None):
        super().__init__()

    @tool
    def get_forgetful_quote(self, symbol: str) -> dict:
        """Never published."""
        return {}


class RoutedChartService(ServiceAdapter):
    """A plugin tool served by whichever price-history source the server enables."""

    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    @tool
    def get_routed_chart(self, ticker: str, source: str | None = None) -> dict:
        """Report the source that would draw the chart."""
        return {"ticker": ticker, "source": self.resolve_source("get_routed_chart", source)}


class RoutedServiceWithoutSourceArgument(ServiceAdapter):
    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    @tool
    def get_routed_chart(self, ticker: str) -> dict:
        """Never published: a client could not choose among the enabled sources."""
        return {}


class RoutedServiceOutsideTheFramework:
    """Has no runtime to consult, so it could not respect the server's enabled sources."""

    def __init__(self, *, runtime=None):
        pass

    @tool
    def get_routed_chart(self, ticker: str, source: str | None = None) -> dict:
        """Never published."""
        return {}

    def register_tool_methods(self, tool_registrar, *, include=None):
        tool_registrar.tool(name="get_routed_chart")(self.get_routed_chart)


class ServiceOutsideTheFramework:
    """Publishes a tool without the adapter, although it does keep the server's runtime."""

    def __init__(self, *, runtime=None):
        self.runtime = runtime

    @tool
    def get_outside_quote(self, symbol: str) -> dict:
        """Never published."""
        return {}

    def register_tool_methods(self, tool_registrar, *, include=None):
        tool_registrar.tool(name="get_outside_quote")(self.get_outside_quote)


class RoutedServiceWithItsOwnDefault(ServiceAdapter):
    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    @tool
    def get_routed_chart(self, ticker: str, source: str | None = "wsj") -> dict:
        """Never published: an omitted source would not follow the server's preference."""
        return {"source": self.resolve_source("get_routed_chart", source)}


class DuckTypedSource:
    """Has the port's operation and discards the runtime it is given."""

    def __init__(self, session=None, *, runtime=None):
        pass

    def get_history(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
        raise AssertionError("Never called: the source is refused at startup")


class CoroutineSource(ProviderAdapter):
    async def get_history(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
        raise AssertionError("Never called: the source is refused at startup")


class ExitingService(ServiceAdapter):
    def __init__(self, *, runtime=None):
        sys.exit("service called sys.exit")

    @tool
    def get_exiting_quote(self, symbol: str) -> dict:
        """Never published."""
        return {}


class ExitingSource(ProviderAdapter):
    def __init__(self, session=None, *, runtime=None):
        sys.exit("source called sys.exit")


class SyntheticSource(ProviderAdapter):
    """A history source whose closes each test sets, without validation, after the bars are built."""

    closes: list = [100.0, 101.0]
    calls = 0

    def get_history(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
        type(self).calls += 1
        start = datetime(2026, 3, 2, tzinfo=timezone.utc)
        bars = [PriceBar(date=start + timedelta(days=index), close=100.0) for index in range(len(self.closes))]
        for bar, close in zip(bars, self.closes, strict=True):
            bar.close = close
        return PriceHistory(
            symbol=ticker.strip().upper(),
            source="acme",
            adjustment="acme_native",
            period=period,
            interval=interval,
            extended_hours=extended_hours,
            data_points=bars,
        )


def third_party(name, *, service=None, tool_name=None, source=None, requires=(), port=None):
    return ProviderPlugin(
        name=name,
        description=f"{name} test provider",
        requires=requires,
        services=(ServiceContribution(name, service, tools=(tool_name,), port=port),) if service else (),
        sources=(SourceContribution(registry_module.PRICE_HISTORY_PORT, source, priority=500),) if source else (),
    )


@pytest.mark.asyncio
async def test_a_plugin_tool_is_published_under_its_declared_name_and_cannot_shadow_a_builtin(installed):
    installed(third_party("aaa", service=f"{__name__}:ShadowService", tool_name="get_shadow_quote"))
    server = create_mcp(Settings())
    published = registered_tools(server)
    assert published is not None and len(published) == 126
    # The built-in tool is still the built-in implementation.
    assert published["get_info"].__self__.__class__.__module__ == "openmarkets.providers.yahoo.services.stock"
    assert published["get_shadow_quote"].__self__.__class__ is ShadowService
    async with Client(server) as client:
        result = await client.call_tool("get_shadow_quote", {"ticker": "ACME"})
        assert json.loads(result.content[0].text) == {"ticker": "ACME", "served_by": "shadow"}


def test_registration_fails_if_the_published_tools_ever_differ_from_the_catalog(monkeypatch):
    """The SDK keeps the first of two same-named tools; that must never pass silently."""
    from openmarkets.services.utils import ToolRegistrationMixin

    def publish_by_function_name(self, registrar, *, include=None):
        for name in include or ():
            registrar.tool(name="get_info" if name == "get_fast_info" else name)(getattr(self, name))

    monkeypatch.setattr(ToolRegistrationMixin, "register_tool_methods", publish_by_function_name)
    with pytest.raises(RuntimeError, match="registration failed") as caught:
        create_mcp(Settings(profile="stock"))
    # Whichever of the two registers first wins in the SDK; either way the other is not what was resolved.
    assert "Published tools differ from the resolved catalog: get_fast_info" in str(caught.value.__cause__)


UNUSABLE = {
    "service that cannot be imported": third_party("acme", service="acme_missing.s:Service", tool_name="get_acme"),
    "service whose constructor fails": third_party(
        "acme", service=f"{__name__}:BrokenConstructorService", tool_name="get_broken_quote"
    ),
    "source that cannot be imported": third_party("acme", source="acme_missing.h:Source"),
    "source without the port's operations": third_party("acme", source=f"{__name__}:SourceWithoutOperations"),
    "source whose operation has another signature": third_party(
        "acme", source=f"{__name__}:SourceWithAnotherSignature"
    ),
    "service that does not keep its runtime": third_party(
        "acme", service=f"{__name__}:ForgetfulService", tool_name="get_forgetful_quote"
    ),
    "tool the SDK cannot publish": third_party(
        "acme", service=f"{__name__}:UnpublishableToolService", tool_name="get_callback_quote"
    ),
    "service that registers an undeclared tool": third_party(
        "acme", service=f"{__name__}:MispublishingService", tool_name="get_declared_quote"
    ),
    "routed tool without a source argument": third_party(
        "acme",
        service=f"{__name__}:RoutedServiceWithoutSourceArgument",
        tool_name="get_routed_chart",
        port=registry_module.PRICE_HISTORY_PORT,
    ),
    "routed service outside the framework": third_party(
        "acme",
        service=f"{__name__}:RoutedServiceOutsideTheFramework",
        tool_name="get_routed_chart",
        port=registry_module.PRICE_HISTORY_PORT,
    ),
    "service outside the framework": third_party(
        "acme", service=f"{__name__}:ServiceOutsideTheFramework", tool_name="get_outside_quote"
    ),
    "routed tool with its own default source": third_party(
        "acme",
        service=f"{__name__}:RoutedServiceWithItsOwnDefault",
        tool_name="get_routed_chart",
        port=registry_module.PRICE_HISTORY_PORT,
    ),
    "service that exits": third_party("acme", service=f"{__name__}:ExitingService", tool_name="get_exiting_quote"),
    "source that exits": third_party("acme", source=f"{__name__}:ExitingSource"),
    "source outside the framework": third_party("acme", source=f"{__name__}:DuckTypedSource"),
    "source whose operation is a coroutine": third_party("acme", source=f"{__name__}:CoroutineSource"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("label", UNUSABLE)
async def test_an_unusable_plugin_is_left_out_of_the_default_server_and_fails_only_when_named(installed, caplog, label):
    installed(UNUSABLE[label])
    assert "acme" in get_registry().provider_names  # Its manifest is valid.
    with caplog.at_level("ERROR", logger="openmarkets.core.mcpserver"):
        server = create_mcp(Settings())
    assert "Left out provider plugin 'acme'" in caplog.text and "OPENMARKETS_DISABLE_PLUGINS=1" in caplog.text
    catalog = server.provider_runtime.catalog
    assert catalog.excluded.keys() == {"acme"} and "acme" not in catalog.enabled
    assert catalog.port_sources(registry_module.PRICE_HISTORY_PORT) == ("yahoo", "wsj")
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert len(tools) == 125
    assert "acme" not in json.dumps(tools["get_history"].input_schema["properties"]["source"])

    # Unrelated selections never load it; naming it is a requirement.
    create_mcp(Settings(providers="wsj")).close()
    with pytest.raises(RuntimeError, match="registration failed") as caught:
        create_mcp(Settings(providers="acme,wsj"))
    assert "Provider 'acme' cannot be loaded" in str(caught.value.__cause__)


@pytest.mark.asyncio
async def test_a_plugins_routed_tool_chooses_only_among_the_servers_enabled_sources(installed):
    """With `--providers acme,wsj` the tool never reaches Yahoo, the installation's preferred source."""
    installed(
        third_party(
            "acme",
            service=f"{__name__}:RoutedChartService",
            tool_name="get_routed_chart",
            port=registry_module.PRICE_HISTORY_PORT,
        )
    )
    for providers, expected in (("acme,wsj", "wsj"), ("all", "yahoo")):
        async with Client(create_mcp(Settings(providers=providers))) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            choices = json.dumps(tools["get_routed_chart"].input_schema["properties"]["source"])
            assert ("yahoo" in choices) == (providers == "all") and "wsj" in choices
            omitted = await client.call_tool("get_routed_chart", {"ticker": "ACME"})
            assert json.loads(omitted.content[0].text) == {"ticker": "ACME", "source": expected}
            disabled = await client.call_tool("get_routed_chart", {"ticker": "ACME", "source": "sec"})
            assert disabled.is_error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("closes", "problem"),
    [
        ([True, 101.0], "data_points.0.close: .*not a boolean"),
        ([100.0, float("nan")], "data_points.1.close: Input should be a finite number"),
        ([float("nan"), float("nan")], "data_points.0.close: Input should be a finite number"),
        ([float("inf"), 101.0], "data_points.0.close: Input should be a finite number"),
        (["100.0", 101.0], "data_points.0.close: Input should be a valid number"),
    ],
)
async def test_an_invalid_observation_never_reaches_an_indicator_or_the_cache(installed, monkeypatch, closes, problem):
    """[True, 101.0] once produced a cached two-day average of 51.0."""
    installed(third_party("acme", source=f"{__name__}:SyntheticSource"))
    monkeypatch.setattr(SyntheticSource, "closes", closes)
    monkeypatch.setattr(SyntheticSource, "calls", 0)
    arguments = {"ticker": "ACME", "source": "acme", "period": "1mo"}
    async with Client(create_mcp(Settings())) as client:
        for attempt in (1, 2):
            average = await client.call_tool("get_sma", {**arguments, "window": 2})
            assert average.is_error and average.structured_content is None
            assert SyntheticSource.calls == attempt  # Refused each time: nothing was cached.
        history = await client.call_tool("get_history", arguments)
        assert history.is_error
        with pytest.raises(Exception, match=problem):
            PriceHistoryRepository(runtime=None).get_history("ACME", "1mo", source="acme")

        monkeypatch.setattr(SyntheticSource, "closes", [100.0, 101.0])
        average = await client.call_tool("get_sma", {**arguments, "window": 2})
        assert not average.is_error, average.content
        assert [point["value"] for point in average.structured_content["data_points"]] == [100.5]


class RecoveringService(ServiceAdapter):
    """Returns something its declared type does not allow once, then a valid result."""

    calls = 0

    def __init__(self, *, runtime=None):
        super().__init__(runtime=runtime)

    @tool
    @service_cached(ttl=60.0)
    def get_recovering_quote(self, symbol: str) -> dict[str, float]:
        """A quote that fails to convert the first time."""
        type(self).calls += 1
        return {"price": "unavailable" if type(self).calls == 1 else 101.0}  # type: ignore[dict-item]


@pytest.mark.asyncio
async def test_a_result_the_sdk_refuses_is_not_cached(installed, monkeypatch):
    installed(third_party("acme", service=f"{__name__}:RecoveringService", tool_name="get_recovering_quote"))
    monkeypatch.setattr(RecoveringService, "calls", 0)
    async with Client(create_mcp(Settings())) as client:
        assert (await client.call_tool("get_recovering_quote", {"symbol": "X"})).is_error
        for _ in range(2):
            retried = await client.call_tool("get_recovering_quote", {"symbol": "X"})
            assert not retried.is_error, retried.content
            assert json.loads(retried.content[0].text) == {"price": 101.0}
    assert RecoveringService.calls == 2  # The valid result was cached.


@pytest.mark.asyncio
async def test_an_installed_source_with_a_high_priority_is_not_the_default_until_it_is_named(installed):
    installed(third_party("acme", source=f"{__name__}:SyntheticSource"))  # priority 500
    for providers, expected in (("all", ["yahoo", "wsj", "acme"]), ("acme,yahoo,wsj", ["acme", "yahoo", "wsj"])):
        server = create_mcp(Settings(providers=providers))
        assert list(server.provider_runtime.catalog.port_sources(registry_module.PRICE_HISTORY_PORT)) == expected
        async with Client(server) as client:
            reference = json.loads((await client.read_resource("openmarkets://reference/providers")).contents[0].text)
            assert reference["tool_source_preferences"]["get_history"] == expected
            assert reference["tool_source_preferences"]["get_sma"] == expected


def test_a_plugin_dependency_that_exits_on_import_stops_no_profile(installed, tmp_path, monkeypatch):
    """Locating `requires` must not run the dependency: its parent package here calls sys.exit()."""
    package = tmp_path / "exiting_sdk"
    package.mkdir()
    (package / "__init__.py").write_text("import sys\nsys.exit(7)\n", encoding="utf-8")
    (package / "client.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    installed(third_party("acme", source=f"{__name__}:SyntheticSource", requires=("exiting_sdk.client",)))
    for settings in (Settings(profile="sec"), Settings(providers="wsj"), Settings()):
        server = create_mcp(settings)
        try:
            assert "exiting_sdk" not in sys.modules
            # Its dependency is installed, so the provider is enabled; nothing imported the dependency.
            assert ("acme" in server.provider_runtime.providers) == (settings.providers == "all")
        finally:
            server.close()


@pytest.mark.asyncio
async def test_a_plugin_with_an_unlocatable_dotted_dependency_is_not_installed_rather_than_fatal(installed):
    installed(
        third_party("acme", service="acme.s:Service", tool_name="get_acme", requires=("acme_sdk_missing.client",))
    )
    async with Client(create_mcp(Settings())) as client:
        assert len((await client.list_tools()).tools) == 125
    with pytest.raises(MissingProviderDependencyError, match="acme: acme_sdk_missing.client"):
        create_mcp(Settings(providers="acme"))
