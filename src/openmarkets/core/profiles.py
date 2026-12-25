"""Workflow profiles and tool-surface selection over the provider registry.

Profiles select workflows; modules select complete specialist surfaces. The
modules, providers, and tool ownership come from the plugin registry, whose
manifests keep import paths as strings so configuration and CLI help load no
provider implementation.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from openmarkets.core.dependencies import discoverable_providers
from openmarkets.core.registry import Registry, get_registry


@dataclass(frozen=True)
class ProfileSpec:
    """Select complete modules (None) or an explicit tool subset per module."""

    tools: Mapping[str, frozenset[str] | None]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "tools",
            MappingProxyType(
                {module: None if names is None else frozenset(names) for module, names in self.tools.items()}
            ),
        )


CURATED_PROFILES: Mapping[str, ProfileSpec] = MappingProxyType(
    {
        "overview": ProfileSpec(
            {
                "stock": frozenset({"get_fast_info", "get_curated_info", "get_history", "get_news"}),
                "financials": frozenset({"get_curated_financials"}),
                "analysis": frozenset({"get_price_targets"}),
                "screener": frozenset({"search_screener_matches"}),
                "markets": frozenset({"get_global_indices"}),
                "fixed_income": frozenset({"get_treasury_yield_curve"}),
                "macroeconomics": frozenset({"get_macroeconomic_series"}),
                "funds": frozenset({"get_fund_overview"}),
                "crypto": frozenset({"get_crypto_info"}),
            }
        ),
        "research": ProfileSpec(
            {
                "stock": frozenset({"get_curated_info", "get_news", "get_valuation_history"}),
                "financials": frozenset({"get_curated_financials"}),
                "analysis": frozenset({"get_price_targets", "get_revenue_estimates", "get_earnings_estimates"}),
                "holdings": frozenset({"get_major_holders"}),
                "sec": frozenset({"get_sec_recent_filings"}),
                "sector_industry": frozenset({"get_sector_overview_for_ticker", "get_sector_top_companies_for_ticker"}),
                "screener": frozenset({"search_screener_matches"}),
            }
        ),
        "trading": ProfileSpec(
            {
                "stock": frozenset({"get_fast_info", "get_history"}),
                "technical_analysis": frozenset(
                    {
                        "get_technical_indicators",
                        "get_volatility_metrics",
                        "get_support_resistance_levels",
                        "get_macd",
                        "get_rsi",
                    }
                ),
                "options": frozenset(
                    {
                        "get_option_expiration_dates",
                        "get_options_by_moneyness",
                        "get_options_volume_analysis",
                        "get_options_skew",
                    }
                ),
                "markets": frozenset({"get_volatility_vix"}),
            }
        ),
        "macro": ProfileSpec(dict.fromkeys(("macroeconomics", "fixed_income", "forex", "commodities", "markets"))),
    }
)
# Preserve existing profile spellings while replacing broad module bundles.
PROFILE_ALIASES: Mapping[str, str] = MappingProxyType(
    {"minimal": "overview", "equities": "research", "quant": "portfolio"}
)
DEFAULT_PROFILE = "full"


# Every module is also a profile, so a module may not take one of these names.
RESERVED_PROFILE_NAMES = frozenset(CURATED_PROFILES) | {DEFAULT_PROFILE} | frozenset(PROFILE_ALIASES)


def profile_catalog(registry: Registry | None = None) -> Mapping[str, ProfileSpec]:
    """Curated workflows, ``full``, one profile per registered module, and aliases."""
    registry = registry or get_registry()
    reserved = RESERVED_PROFILE_NAMES & set(registry.modules)
    if reserved:
        raise ValueError(f"Module names collide with reserved profile names: {', '.join(sorted(reserved))}")
    catalog = {
        **CURATED_PROFILES,
        DEFAULT_PROFILE: ProfileSpec(dict.fromkeys(registry.modules)),
        **{name: ProfileSpec({name: None}) for name in registry.modules},
    }
    catalog.update({alias: catalog[target] for alias, target in PROFILE_ALIASES.items() if target in catalog})
    return MappingProxyType(catalog)


def selected_modules(profile: str, modules: str = "", registry: Registry | None = None) -> tuple[str, ...]:
    """Resolve a profile or explicit comma-separated module list, failing on typos."""
    registry = registry or get_registry()
    catalog = profile_catalog(registry)
    profile = profile.strip().lower().replace("-", "_")
    if profile not in catalog:
        raise ValueError(f"Invalid profile '{profile}'. Must be one of: {', '.join(sorted(catalog))}")
    if not modules.strip():
        unknown = set(catalog[profile].tools) - set(registry.modules)
        if unknown:
            raise ValueError(f"Unknown profile modules: {', '.join(sorted(unknown))}")
        return tuple(catalog[profile].tools)
    names = tuple(dict.fromkeys(name.strip().lower().replace("-", "_") for name in modules.split(",")))
    if any(name not in registry.modules for name in names):
        raise ValueError(f"Invalid modules '{modules}'. Must be chosen from: {', '.join(registry.modules)}")
    return names


def selected_providers(providers: str = "all", registry: Registry | None = None) -> frozenset[str]:
    """Resolve provider filtering independently of workflow and module selection.

    ``all`` selects every registered provider whose dependencies can be
    located, so an installation serves what it has. Naming a provider is a
    requirement: catalog resolution reports its missing dependencies.
    """
    registry = registry or get_registry()
    if providers.strip().lower() == "all":
        return discoverable_providers(registry)
    names = frozenset(name.strip().lower() for name in providers.split(","))
    # A rejected plugin's name was never validated, so it need not be lowercase.
    rejected = {name.lower(): reason for name, reason in registry.rejected.items()}
    for name in sorted(names & rejected.keys()):
        raise ValueError(f"Provider '{name}' is unavailable: {rejected[name]}")
    if not names or not names <= registry.provider_names:
        raise ValueError(
            f"Invalid providers '{providers}'. Must be 'all' or chosen from: "
            f"{', '.join(sorted(registry.provider_names))}"
        )
    return names
