"""Validate selected provider dependencies before loading their adapters."""

from importlib.util import find_spec

from openmarkets.core.profiles import PROVIDER_NAMES

_PROVIDER_IMPORTS = {
    name: ("curl_cffi", "yfinance", "pandas", "numpy") if name == "yahoo" else ("curl_cffi",) for name in PROVIDER_NAMES
}


class MissingProviderDependencyError(RuntimeError):
    """The selected tool surface requires a missing provider dependency."""


def require_providers(providers: set[str] | frozenset[str]) -> None:
    """Give an actionable install command without importing unselected providers.

    Check module discoverability only: find_spec does not execute imports or
    validate binary compatibility. Package resolvers enforce versions. Import
    errors inside installed libraries remain visible when those libraries load;
    this preflight does not check upstream service health or connectivity.
    """
    missing = {
        provider: tuple(name for name in _PROVIDER_IMPORTS[provider] if find_spec(name) is None)
        for provider in sorted(providers)
    }
    missing = {provider: names for provider, names in missing.items() if names}
    if missing:
        details = "; ".join(f"{provider}: {', '.join(names)}" for provider, names in missing.items())
        raise MissingProviderDependencyError(
            f"Missing provider dependencies ({details}). "
            "Install with: pip install openmarkets. "
            "Or narrow --modules/--providers."
        )
