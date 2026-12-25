"""Validate selected provider dependencies before loading their adapters."""

from collections.abc import Iterable
from importlib.machinery import PathFinder
from importlib.util import find_spec

from openmarkets.core.registry import ProviderPlugin, Registry, get_registry


class MissingProviderDependencyError(RuntimeError):
    """The selected tool surface requires a missing provider dependency."""


def _locatable(name: str) -> bool:
    """Whether Python can locate a module, without running any of its code; never raises.

    ``find_spec`` imports the parents of a dotted name, which would run a
    dependency's code while a selection is only being validated: a parent
    package that exits or hangs on import would stop every profile. Only the
    top-level name goes through ``find_spec``, which imports nothing; each
    further part is looked up in the search locations of the one before it.
    """
    head, *parts = name.split(".")
    try:
        spec = find_spec(head)
        for part in parts:
            if spec is None or spec.submodule_search_locations is None:
                return False
            # The last part alone: given a dotted name, a namespace package looks up its imported parent.
            spec = PathFinder.find_spec(part, list(spec.submodule_search_locations))
        return spec is not None
    except Exception:
        return False


def missing_dependencies(plugin: ProviderPlugin) -> tuple[str, ...]:
    """Required modules of a provider that Python cannot locate."""
    return tuple(name for name in plugin.requires if not _locatable(name))


def discoverable_providers(registry: Registry | None = None) -> frozenset[str]:
    """Registered providers whose declared dependencies Python can locate.

    Locating a dependency does not import it, so this says nothing about
    whether the provider loads or its upstream service answers.
    """
    registry = registry or get_registry()
    return frozenset(name for name, plugin in registry.providers.items() if not missing_dependencies(plugin))


def require_providers(providers: set[str] | frozenset[str], registry: Registry | None = None) -> None:
    """Give an actionable install command without importing unselected providers.

    Check module discoverability only: find_spec does not execute imports or
    validate binary compatibility. Package resolvers enforce versions. Import
    errors inside installed libraries remain visible when those libraries load;
    this preflight does not check upstream service health or connectivity.
    """
    registry = registry or get_registry()
    problem = describe_missing_dependencies(providers, registry)
    if problem:
        raise MissingProviderDependencyError(f"{problem} Or select other providers with --providers.")


def describe_missing_dependencies(providers: Iterable[str], registry: Registry) -> str:
    """Name each provider's missing modules and how to install them; empty if none is missing."""
    missing = {provider: missing_dependencies(registry.providers[provider]) for provider in sorted(providers)}
    missing = {provider: names for provider, names in missing.items() if names}
    if not missing:
        return ""
    details = "; ".join(f"{provider}: {', '.join(names)}" for provider, names in missing.items())
    hints = " ".join(
        f"'{hint}'" if set(hint) & set("[]<>=! ") else hint
        for hint in dict.fromkeys(registry.providers[name].install_hint for name in missing)
        if hint
    )
    return f"Missing provider dependencies ({details})." + (f" Install with: pip install {hints}." if hints else "")
