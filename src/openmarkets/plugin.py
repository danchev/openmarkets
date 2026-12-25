"""Public API for provider plugins.

A plugin distribution declares an entry point in the ``openmarkets.providers``
group that resolves to a :class:`ProviderPlugin` manifest::

    [project.entry-points."openmarkets.providers"]
    acme = "openmarkets_acme:plugin"

Import the manifest types from here in the module holding the manifest, and the
framework types (``ServiceAdapter``, ``tool``, ``ProviderAdapter`` ...) in the
modules holding services and repositories. Framework types are resolved lazily,
so importing a manifest loads no transport or MCP dependency.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from openmarkets.core.registry import (
    API_VERSION,
    ENTRY_POINT_GROUP,
    MARKET_INDICES_PORT,
    PRICE_HISTORY_PORT,
    PluginError,
    ProviderPlugin,
    ServiceContribution,
    SourceContribution,
)

if TYPE_CHECKING:
    from openmarkets.core.exceptions import (
        APIError,
        DataUnavailableError,
        OpenMarketsException,
        ProviderContractError,
        ProviderUnavailableError,
    )
    from openmarkets.core.ports import BENCHMARKS, MarketIndexSource, PriceHistorySource
    from openmarkets.core.provider import (
        ProviderAdapter,
        dataframe_records,
        decode_model,
        provider_model,
        provider_operation,
        require_dataframe,
        require_mapping,
        validate_provider_resources,
    )
    from openmarkets.core.runtime import ProviderRuntime
    from openmarkets.schemas.history import SPLIT_DIVIDEND_ADJUSTED
    from openmarkets.services.adapter import ServiceAdapter, service_cached
    from openmarkets.services.utils import tool

_LAZY = {
    **dict.fromkeys(
        (
            "APIError",
            "DataUnavailableError",
            "OpenMarketsException",
            "ProviderContractError",
            "ProviderUnavailableError",
        ),
        "openmarkets.core.exceptions",
    ),
    **dict.fromkeys(("BENCHMARKS", "MarketIndexSource", "PriceHistorySource"), "openmarkets.core.ports"),
    **dict.fromkeys(
        (
            "ProviderAdapter",
            "dataframe_records",
            "decode_model",
            "provider_model",
            "provider_operation",
            "require_dataframe",
            "require_mapping",
            "validate_provider_resources",
        ),
        "openmarkets.core.provider",
    ),
    "ProviderRuntime": "openmarkets.core.runtime",
    "SPLIT_DIVIDEND_ADJUSTED": "openmarkets.schemas.history",
    "ServiceAdapter": "openmarkets.services.adapter",
    "service_cached": "openmarkets.services.adapter",
    "tool": "openmarkets.services.utils",
}

__all__ = [
    "API_VERSION",
    "BENCHMARKS",
    "ENTRY_POINT_GROUP",
    "MARKET_INDICES_PORT",
    "PRICE_HISTORY_PORT",
    "SPLIT_DIVIDEND_ADJUSTED",
    "APIError",
    "DataUnavailableError",
    "MarketIndexSource",
    "OpenMarketsException",
    "PluginError",
    "PriceHistorySource",
    "ProviderAdapter",
    "ProviderContractError",
    "ProviderPlugin",
    "ProviderRuntime",
    "ProviderUnavailableError",
    "ServiceAdapter",
    "ServiceContribution",
    "SourceContribution",
    "dataframe_records",
    "decode_model",
    "provider_model",
    "provider_operation",
    "require_dataframe",
    "require_mapping",
    "service_cached",
    "tool",
    "validate_provider_resources",
]


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        value = getattr(import_module(_LAZY[name]), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
