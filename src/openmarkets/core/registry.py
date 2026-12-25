"""Provider plugin manifests and the registry that composes them.

A provider is a plugin: a small manifest naming the services and port sources
it contributes. Targets stay ``"package.module:attribute"`` strings, so
building the registry, validating configuration, and printing CLI help import
no provider implementation and none of its optional dependencies.

Built-in providers ship with this package. Third-party providers are discovered
through the ``openmarkets.providers`` entry-point group.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from importlib.metadata import entry_points
from types import MappingProxyType
from typing import Any

logger = logging.getLogger(__name__)

API_VERSION = 1
ENTRY_POINT_GROUP = "openmarkets.providers"
DISABLE_PLUGINS_ENV = "OPENMARKETS_DISABLE_PLUGINS"

PRICE_HISTORY_PORT = "price_history"
MARKET_INDICES_PORT = "market_indices"
# Every port a service or source may name. The core package defines them; a plugin cannot add one.
PORTS: tuple[str, ...] = (PRICE_HISTORY_PORT, MARKET_INDICES_PORT)

_NAME = re.compile(r"[a-z][a-z0-9_]*")
_IMPORT_NAME = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")
_TARGET = re.compile(r"[A-Za-z_][\w.]*:[A-Za-z_]\w*")


@dataclass(frozen=True)
class ServiceContribution:
    """One service class published into a module.

    ``tools`` names every tool the service publishes; tool names are unique
    across all providers. A service with ``port`` is routed: its tools are
    served by whichever enabled providers registered a source for that port.
    A provider's services, routed or not, are published only when that
    provider is selected.
    """

    module: str
    target: str
    tools: tuple[str, ...]
    port: str | None = None


@dataclass(frozen=True)
class SourceContribution:
    """One provider's implementation of a port; higher priority is preferred."""

    port: str
    target: str
    priority: int = 0


@dataclass(frozen=True)
class ProviderPlugin:
    """Import-light description of everything one provider contributes.

    ``requires`` lists importable module names checked before any service of
    this provider loads. ``install_hint`` is the requirement shown to operators
    when one is missing.
    """

    name: str
    description: str
    requires: tuple[str, ...] = ()
    install_hint: str = ""
    services: tuple[ServiceContribution, ...] = ()
    sources: tuple[SourceContribution, ...] = ()
    api_version: int = API_VERSION


@dataclass(frozen=True)
class RegisteredService:
    """A contribution together with the provider that registered it.

    ``owner`` is None for the routed services that ship with the core package.
    """

    owner: str | None
    contribution: ServiceContribution


# Routed services owned by the core package. They publish a tool only when at
# least one enabled provider supplies a source for the port.
CORE_SERVICES: tuple[ServiceContribution, ...] = (
    ServiceContribution(
        "stock",
        "openmarkets.services.history:PriceHistoryService",
        tools=("get_history",),
        port=PRICE_HISTORY_PORT,
    ),
    ServiceContribution(
        "technical_analysis",
        "openmarkets.services.technical_analysis:TechnicalAnalysisService",
        tools=(
            "get_sma",
            "get_ema",
            "get_rsi",
            "get_macd",
            "get_bollinger_bands",
            "get_technical_indicators",
            "get_volatility_metrics",
            "get_support_resistance_levels",
        ),
        port=PRICE_HISTORY_PORT,
    ),
    ServiceContribution(
        "markets",
        "openmarkets.services.indices:MarketIndexService",
        tools=("get_global_indices", "get_volatility_vix"),
        port=MARKET_INDICES_PORT,
    ),
)

BUILTIN_PLUGINS: tuple[str, ...] = (
    "openmarkets.providers.yahoo:plugin",
    "openmarkets.providers.wsj:plugin",
    "openmarkets.providers.sec:plugin",
    "openmarkets.providers.fred:plugin",
    "openmarkets.providers.greenmarkets:plugin",
)
# Each built-in provider is named after its package. No other plugin can hold one of these names.
BUILTIN_PROVIDERS = frozenset(target.partition(":")[0].rpartition(".")[2] for target in BUILTIN_PLUGINS)


class PluginError(RuntimeError):
    """A provider plugin is malformed, incompatible, or conflicts with another."""


def load_target(target: str) -> Any:
    """Import the object named by a ``"package.module:attribute"`` target."""
    module_name, _, attribute = target.partition(":")
    return getattr(import_module(module_name), attribute)


class Registry:
    """Immutable composition of provider plugins and core routed services.

    Construction validates the whole composition and raises PluginError on any
    defect. ``rejected`` records third-party plugins left out of it, by name.
    ``third_party`` names the admitted providers that do not ship with this
    package, and ``distributions`` the installed package each one came from;
    ``reserved_modules`` are names no provider may use for a module.
    """

    def __init__(
        self,
        plugins: Iterable[ProviderPlugin],
        *,
        core_services: Iterable[ServiceContribution] = CORE_SERVICES,
        rejected: Mapping[str, str] | None = None,
        third_party: Iterable[str] = (),
        distributions: Mapping[str, str] | None = None,
        reserved_modules: Iterable[str] = (),
    ) -> None:
        providers: dict[str, ProviderPlugin] = {}
        for plugin in plugins:
            _validate_plugin(plugin)
            if plugin.name in providers:
                raise PluginError(f"Provider '{plugin.name}' is registered more than once")
            providers[plugin.name] = plugin
        self._providers: Mapping[str, ProviderPlugin] = MappingProxyType(providers)
        self._rejected: Mapping[str, str] = MappingProxyType(dict(rejected or {}))
        self._third_party = frozenset(third_party).intersection(providers)
        self._distributions: Mapping[str, str] = MappingProxyType(dict(distributions or {}))
        reserved = frozenset(reserved_modules)

        services = [RegisteredService(None, contribution) for contribution in core_services]
        services += [
            RegisteredService(plugin.name, contribution)
            for plugin in providers.values()
            for contribution in plugin.services
        ]
        by_module: dict[str, list[RegisteredService]] = {}
        declared: dict[str, RegisteredService] = {}
        for service in services:
            contribution = service.contribution
            label = service.owner or "core"
            if (
                not isinstance(contribution, ServiceContribution)
                or not _is_name(contribution.module)
                or not _is_target(contribution.target)
                or not (contribution.port is None or _is_name(contribution.port))
            ):
                raise PluginError(f"Provider '{label}' declares an invalid service: {contribution}")
            if contribution.port is not None:
                _check_port(contribution.port, label)
            if contribution.module in reserved:
                raise PluginError(
                    f"Module '{contribution.module}' of provider '{label}' is reserved for a profile of that name"
                )
            tools = contribution.tools
            if not isinstance(tools, tuple) or not tools or not all(_is_name(tool) for tool in tools):
                raise PluginError(f"Service {contribution.target} must declare the tools it publishes")
            if len(set(tools)) != len(tools):
                raise PluginError(f"Service {contribution.target} declares a tool more than once")
            for tool in tools:
                if tool in declared:
                    other = declared[tool]
                    raise PluginError(
                        f"Tool '{tool}' of provider '{label}' is already published by "
                        f"'{other.owner or 'core'}' ({other.contribution.target})"
                    )
                declared[tool] = service
            by_module.setdefault(contribution.module, []).append(service)
        self._modules: Mapping[str, tuple[RegisteredService, ...]] = MappingProxyType(
            {module: tuple(by_module[module]) for module in sorted(by_module)}
        )
        self._declared: Mapping[str, RegisteredService] = MappingProxyType(declared)

        ports: dict[str, list[tuple[str, SourceContribution]]] = {}
        for plugin in providers.values():
            for source in plugin.sources:
                if (
                    not isinstance(source, SourceContribution)
                    or not _is_name(source.port)
                    or not _is_target(source.target)
                    or not isinstance(source.priority, int)
                ):
                    raise PluginError(f"Provider '{plugin.name}' declares an invalid source: {source}")
                _check_port(source.port, plugin.name)
                entries = ports.setdefault(source.port, [])
                if any(name == plugin.name for name, _ in entries):
                    raise PluginError(f"Provider '{plugin.name}' registers port '{source.port}' more than once")
                entries.append((plugin.name, source))
        self._ports: Mapping[str, tuple[tuple[str, SourceContribution], ...]] = MappingProxyType(
            {
                port: tuple(sorted(entries, key=lambda entry: (-entry[1].priority, entry[0])))
                for port, entries in ports.items()
            }
        )

    @property
    def providers(self) -> Mapping[str, ProviderPlugin]:
        return self._providers

    @property
    def provider_names(self) -> frozenset[str]:
        return frozenset(self._providers)

    @property
    def rejected(self) -> Mapping[str, str]:
        """Third-party plugins excluded from this registry, with the reason."""
        return self._rejected

    @property
    def third_party(self) -> frozenset[str]:
        """Admitted providers that were installed separately from this package."""
        return self._third_party

    @property
    def distributions(self) -> Mapping[str, str]:
        """The installed package each discovered third-party provider came from."""
        return self._distributions

    @property
    def ports(self) -> tuple[str, ...]:
        """Ports that at least one provider implements."""
        return tuple(self._ports)

    @property
    def modules(self) -> tuple[str, ...]:
        """Module names in stable alphabetical order."""
        return tuple(self._modules)

    @property
    def services(self) -> tuple[RegisteredService, ...]:
        """Every registered service, grouped by module."""
        return tuple(service for members in self._modules.values() for service in members)

    def module_services(self, module: str) -> tuple[RegisteredService, ...]:
        return self._modules[module]

    def port_sources(self, port: str) -> tuple[str, ...]:
        """Providers implementing a port, most preferred first."""
        return tuple(name for name, _ in self._ports.get(port, ()))

    def load_source(self, port: str, provider: str) -> Any:
        """Import one provider's implementation of a port."""
        for name, source in self._ports.get(port, ()):
            if name == provider:
                return load_target(source.target)
        raise ValueError(f"Provider '{provider}' does not implement {port}")

    def service_sources(self, service: RegisteredService) -> tuple[str, ...]:
        """Providers able to serve a service's tools, most preferred first."""
        if service.contribution.port is not None:
            return self.port_sources(service.contribution.port)
        assert service.owner is not None  # core services are always routed
        return (service.owner,)

    def published_sources(self, service: RegisteredService, enabled: frozenset[str] | set[str]) -> tuple[str, ...]:
        """Enabled providers serving a service; empty when it must not be published.

        A provider's service is published only when that provider is enabled,
        even if other enabled providers could serve the port it is routed over.
        """
        if service.owner is not None and service.owner not in enabled:
            return ()
        return tuple(source for source in self.service_sources(service) if source in enabled)

    def tool_service(self, module: str, tool: str) -> RegisteredService:
        """Find the service that publishes a tool without importing any service."""
        service = self._declared.get(tool)
        if service is None:
            raise ValueError(f"Unknown tool in {module}: {tool}")
        if service.contribution.module != module:
            raise ValueError(f"Tool {tool} belongs to {service.contribution.module}, not {module}")
        return service

    def tool_sources(self, module: str, tool: str) -> tuple[str, ...]:
        return self.service_sources(self.tool_service(module, tool))

    def routed_port(self, tool: str) -> str | None:
        """Port of a multi-source tool, or None for other tools."""
        service = self._declared.get(tool)
        return None if service is None else service.contribution.port


def _is_name(value: object) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def _is_target(value: object) -> bool:
    return isinstance(value, str) and _TARGET.fullmatch(value) is not None


def _check_port(port: str, provider: str) -> None:
    """Refuse a port nothing routes: its source would never be used, nor its tools published."""
    if port not in PORTS:
        raise PluginError(f"Provider '{provider}' names unknown port '{port}'; the ports are {', '.join(PORTS)}")


def _validate_plugin(plugin: object) -> None:
    if not isinstance(plugin, ProviderPlugin):
        raise PluginError(f"Expected a ProviderPlugin, got {type(plugin).__name__}")
    if not _is_name(plugin.name) or plugin.name == "all":
        raise PluginError(f"Invalid provider name: {plugin.name!r}")
    if plugin.api_version != API_VERSION:
        raise PluginError(
            f"Provider '{plugin.name}' targets plugin API {plugin.api_version}; this openmarkets supports {API_VERSION}"
        )
    if not isinstance(plugin.description, str) or not plugin.description.strip():
        raise PluginError(f"Provider '{plugin.name}' must have a description")
    if not isinstance(plugin.requires, tuple) or not all(
        isinstance(name, str) and _IMPORT_NAME.fullmatch(name) for name in plugin.requires
    ):
        raise PluginError(f"Provider '{plugin.name}' must list required modules as a tuple of import names")
    if not isinstance(plugin.install_hint, str):
        raise PluginError(f"Provider '{plugin.name}' must give its install hint as text")
    if not isinstance(plugin.services, tuple) or not isinstance(plugin.sources, tuple):
        raise PluginError(f"Provider '{plugin.name}' must declare services and sources as tuples")


def plugins_disabled() -> bool:
    """Whether the operator turned third-party plugins off, in the environment or in ``.env``.

    Raises:
        ValueError: If the switch is set to something that is neither on nor off.
    """
    # Settings are validated against the registry, so they are read at call time.
    from openmarkets.core.config import PluginSwitch

    return PluginSwitch().disable_plugins


def build_registry() -> Registry:
    """Compose built-in providers, then admit third-party plugins one at a time.

    Built-in providers and the core routed services always win: a third-party
    plugin that fails to load, exits, is malformed, reuses a provider name,
    declares a tool that is already published, names an unknown port, shares its
    provider name with another installed plugin, or names a module after a
    profile is rejected and logged, and the rest of the server is unaffected.
    Naming a rejected provider in ``--providers`` then fails with the recorded
    reason. Set OPENMARKETS_DISABLE_PLUGINS=1, in the environment or in
    ``.env``, to ignore third-party plugins entirely.
    """
    # Profiles are defined over the registry, so their names are read at call time.
    from openmarkets.core.profiles import RESERVED_PROFILE_NAMES

    builtin: list[ProviderPlugin] = [load_target(target) for target in BUILTIN_PLUGINS]
    # A defect in a built-in provider is a packaging error.
    registry = Registry(builtin, reserved_modules=RESERVED_PROFILE_NAMES)
    if plugins_disabled():
        return registry
    admitted: list[ProviderPlugin] = []
    rejected: dict[str, str] = {}
    distributions: dict[str, str] = {}
    candidates = sorted(
        (item for item in entry_points(group=ENTRY_POINT_GROUP) if item.value not in BUILTIN_PLUGINS),
        key=lambda item: item.name,
    )
    claims = Counter(item.name for item in candidates)
    for entry_point in candidates:
        distribution = getattr(getattr(entry_point, "dist", None), "name", None) or "an unknown distribution"
        try:
            if claims[entry_point.name] > 1:
                # Keeping either would let installation order decide whose data the name means.
                raise PluginError(
                    f"provider name '{entry_point.name}' is claimed by {claims[entry_point.name]} installed plugins"
                )
            plugin = entry_point.load()
            _validate_plugin(plugin)
            if plugin.name != entry_point.name:
                raise PluginError(f"entry point '{entry_point.name}' must be named after its provider '{plugin.name}'")
            registry = Registry(
                [*builtin, *admitted, plugin],
                third_party=[item.name for item in (*admitted, plugin)],
                reserved_modules=RESERVED_PROFILE_NAMES,
            )
        # A third-party defect of any kind, including an attempt to exit, must not stop the server.
        except (Exception, SystemExit) as exc:
            reason = f"{type(exc).__name__}: {exc}"
            rejected[entry_point.name] = f"plugin from {distribution} was rejected ({reason})"
            logger.error(
                "Rejected provider plugin '%s' from %s: %s. Uninstall it or set %s=1.",
                entry_point.name,
                distribution,
                reason,
                DISABLE_PLUGINS_ENV,
            )
            continue
        admitted.append(plugin)
        distributions[plugin.name] = distribution
    return Registry(
        [*builtin, *admitted],
        rejected={name: reason for name, reason in rejected.items() if name not in registry.provider_names},
        third_party=[plugin.name for plugin in admitted],
        distributions=distributions,
        reserved_modules=RESERVED_PROFILE_NAMES,
    )


@lru_cache(maxsize=1)
def get_registry() -> Registry:
    """The process-wide registry; installed plugins are fixed at first use."""
    return build_registry()
