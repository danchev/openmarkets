"""The tool surface of one server, resolved once from the provider registry.

Configuration validation, tool registration, request routing, and the provider
reference all read one ``ServerCatalog``, so they cannot disagree about which
providers are enabled, which tools are published, or which sources serve them.

Three sets of providers are distinguished throughout:

- *registered*: every provider in the registry;
- *enabled*: the registered providers this server may use. ``--providers all``
  enables the ones whose dependencies can be located; naming providers enables
  exactly those, and resolution fails if a dependency of any of them is
  missing, whether or not the selected tools use that provider;
- *required*: the enabled providers that the published tools actually use.
  Only these are imported.

Sources of a multi-source tool are ordered by the priority in their manifests.
Under ``--providers all`` the sources of third-party providers follow the
built-in ones whatever their priority, so installing a package cannot change
which provider answers a request that names no source. Naming providers is the
operator's consent to the priorities those providers declare.

Resolution reads manifests and locates dependencies; it imports no provider.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from openmarkets.core.dependencies import describe_missing_dependencies, require_providers
from openmarkets.core.profiles import DEFAULT_PROFILE, profile_catalog, selected_modules, selected_providers
from openmarkets.core.registry import RegisteredService, Registry, get_registry


@dataclass(frozen=True)
class PublishedTool:
    """One published tool: its owner and the enabled providers that serve it."""

    name: str
    module: str
    service: RegisteredService
    sources: tuple[str, ...]

    @property
    def port(self) -> str | None:
        """Port of a multi-source tool, or None when only its owner serves it."""
        return self.service.contribution.port


@dataclass(frozen=True)
class ServerCatalog:
    """Immutable answer to "what does this server publish, and who serves it?"."""

    registry: Registry = field(repr=False)
    profile: str
    explicit: bool
    enabled: frozenset[str]
    tools: Mapping[str, PublishedTool]
    excluded: Mapping[str, str]
    skipped: str = ""
    """What is missing from the providers ``all`` left out; empty when it left none out."""

    @property
    def registered(self) -> frozenset[str]:
        return self.registry.provider_names

    @property
    def required(self) -> frozenset[str]:
        """Enabled providers whose code the published tools need."""
        owners = {owner for tool in self.tools.values() if (owner := tool.service.owner) is not None}
        return frozenset(owners | {source for tool in self.tools.values() for source in tool.sources})

    @property
    def modules(self) -> tuple[str, ...]:
        """Modules with at least one published tool, in publication order."""
        return tuple(dict.fromkeys(tool.module for tool in self.tools.values()))

    @property
    def services(self) -> tuple[tuple[RegisteredService, frozenset[str]], ...]:
        """Each service that publishes something, with the tool names it publishes."""
        grouped: dict[RegisteredService, set[str]] = {}
        for tool in self.tools.values():
            grouped.setdefault(tool.service, set()).add(tool.name)
        return tuple((service, frozenset(names)) for service, names in grouped.items())

    @property
    def source_choices(self) -> dict[str, tuple[str, ...]]:
        """Enabled sources of each published multi-source tool, most preferred first."""
        return {tool.name: tool.sources for tool in self.tools.values() if tool.port is not None}

    def port_sources(self, port: str) -> tuple[str, ...]:
        """Enabled providers implementing a port, most preferred first."""
        enabled = tuple(source for source in self.registry.port_sources(port) if source in self.enabled)
        return _preference_order(self.registry, enabled, explicit=self.explicit)

    def select_source(self, port: str, requested: str | None, *, subject: str) -> str:
        """Choose one source for a request; never switch sources after a failure.

        A requested source must be enabled for the port. Otherwise the most
        preferred enabled source is used.
        """
        choices = self.port_sources(port)
        if requested is None:
            if not choices:
                raise ValueError(f"No enabled source supports {subject}")
            return choices[0]
        if requested not in choices:
            if not self.explicit and requested in self.registry.port_sources(port) and requested not in self.excluded:
                # Left out of "all" only because its dependencies are not installed.
                require_providers({requested}, self.registry)
            raise ValueError(f"Source '{requested}' is not enabled for {subject}")
        return requested


def _preference_order(registry: Registry, sources: tuple[str, ...], *, explicit: bool) -> tuple[str, ...]:
    """Order in which sources answer a request that names none.

    ``sources`` arrive in manifest priority order. Unless providers were named,
    built-in sources keep that order and third-party ones follow them.
    """
    if explicit:
        return sources
    third_party = registry.third_party
    return tuple(sorted(sources, key=lambda source: source in third_party))


def resolve_catalog(
    profile: str = DEFAULT_PROFILE,
    modules: str = "",
    providers: str = "all",
    registry: Registry | None = None,
    *,
    excluded: Mapping[str, str] | None = None,
    allow_empty: bool = False,
) -> ServerCatalog:
    """Apply the workflow, the explicit module override, then provider filtering.

    A provider's services are published only when that provider is enabled, and
    a workflow subset may take one provider's tools from a module shared by
    several. Unknown tools, modules, profiles, and providers are configuration
    errors. ``excluded`` names providers found unusable while starting a server
    with ``providers="all"``; naming a provider never excludes it. A server
    must publish something; ``allow_empty`` is for callers that only route.

    Raises:
        MissingProviderDependencyError: If a named provider's dependency cannot
            be located. Settings validation, server creation, and a runtime
            built from provider names all resolve here, so they agree.
    """
    registry = registry or get_registry()
    module_names = selected_modules(profile, modules, registry)
    profile = profile.strip().lower().replace("-", "_")
    explicit = providers.strip().lower() != "all"
    enabled = selected_providers(providers, registry)
    if explicit:
        require_providers(enabled, registry)
    skipped = describe_missing_dependencies(registry.provider_names - enabled, registry) if not explicit else ""
    excluded = {} if explicit else dict(excluded or {})
    enabled = enabled.difference(excluded)
    profiles = profile_catalog(registry)
    tools: dict[str, PublishedTool] = {}
    for module in module_names:
        subset = None if modules.strip() else profiles[profile].tools[module]
        for name in sorted(subset or ()):
            registry.tool_service(module, name)  # Unknown or misplaced names are configuration errors.
        for service in registry.module_services(module):
            sources = _preference_order(registry, registry.published_sources(service, enabled), explicit=explicit)
            for name in service.contribution.tools if sources else ():
                if subset is None or name in subset:
                    tools[name] = PublishedTool(name, module, service, sources)
    if not tools and not allow_empty:
        raise ValueError(
            "The selected modules and providers have no tools in common" + (f". {skipped}" if skipped else "")
        )
    return ServerCatalog(
        registry=registry,
        profile=profile,
        explicit=explicit,
        enabled=frozenset(enabled),
        tools=MappingProxyType(tools),
        excluded=MappingProxyType(excluded),
        skipped=skipped,
    )
