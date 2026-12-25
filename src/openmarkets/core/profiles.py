"""Dependency-free catalog of modules, profiles, and tool provider ownership.

Profiles select workflows; modules select complete specialist surfaces.
Import paths remain strings so configuration and CLI help load no providers.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from openmarkets.services.adapter import ServiceAdapter


@dataclass(frozen=True)
class ModuleSpec:
    service_class: str
    default_provider: str


MODULES: Mapping[str, ModuleSpec] = MappingProxyType(
    {
        "analysis": ModuleSpec("AnalysisService", "yahoo"),
        "assetfeed": ModuleSpec("AssetFeedService", "assetfeed"),
        "commodities": ModuleSpec("CommoditiesService", "wsj"),
        "crypto": ModuleSpec("CryptoService", "yahoo"),
        "financials": ModuleSpec("FinancialsService", "yahoo"),
        "fixed_income": ModuleSpec("FixedIncomeService", "wsj"),
        "forex": ModuleSpec("ForexService", "wsj"),
        "funds": ModuleSpec("FundsService", "yahoo"),
        "holdings": ModuleSpec("HoldingsService", "yahoo"),
        "macroeconomics": ModuleSpec("MacroeconomicsService", "fred"),
        "markets": ModuleSpec("MarketsService", "yahoo"),
        "options": ModuleSpec("OptionsService", "yahoo"),
        "portfolio": ModuleSpec("PortfolioService", "yahoo"),
        "screener": ModuleSpec("ScreenerService", "yahoo"),
        "sec": ModuleSpec("SECService", "sec"),
        "sector_industry": ModuleSpec("SectorIndustryService", "yahoo"),
        "stock": ModuleSpec("StockService", "yahoo"),
        "technical_analysis": ModuleSpec("TechnicalAnalysisService", "yahoo"),
    }
)


@dataclass(frozen=True)
class ToolCapability:
    """Available sources, in preference order, separate from workflow membership."""

    module: str
    sources: tuple[str, ...]


TOOL_CAPABILITIES: Mapping[str, ToolCapability] = MappingProxyType(
    {
        "get_history": ToolCapability("stock", ("yahoo", "wsj")),
        **{
            name: ToolCapability("technical_analysis", ("yahoo", "wsj"))
            for name in (
                "get_sma",
                "get_ema",
                "get_rsi",
                "get_macd",
                "get_bollinger_bands",
                "get_technical_indicators",
                "get_volatility_metrics",
                "get_support_resistance_levels",
            )
        },
        "get_global_indices": ToolCapability("markets", ("wsj", "yahoo")),
        "get_volatility_vix": ToolCapability("markets", ("wsj", "yahoo")),
        "get_fertilizer_price_index": ToolCapability("commodities", ("greenmarkets",)),
    }
)
PROVIDER_NAMES = frozenset(
    {spec.default_provider for spec in MODULES.values()}
    | {source for capability in TOOL_CAPABILITIES.values() for source in capability.sources}
)


def tool_sources(module: str, tool_name: str) -> tuple[str, ...]:
    capability = TOOL_CAPABILITIES.get(tool_name)
    if capability is not None:
        if capability.module != module:
            raise ValueError(f"Tool {tool_name} belongs to {capability.module}, not {module}")
        return capability.sources
    return (MODULES[module].default_provider,)


def module_sources(module: str) -> frozenset[str]:
    return frozenset(
        {MODULES[module].default_provider}
        | {
            source
            for capability in TOOL_CAPABILITIES.values()
            if capability.module == module
            for source in capability.sources
        }
    )


def load_service(module_name: str) -> type["ServiceAdapter"]:
    """Import one selected adapter without importing other service modules."""
    module = import_module(f"openmarkets.services.{module_name}")
    return getattr(module, MODULES[module_name].service_class)


@dataclass(frozen=True)
class ProfileSpec:
    """Select complete modules (None) or an explicit tool subset per module."""

    tools: Mapping[str, frozenset[str] | None]

    def __post_init__(self) -> None:
        unknown = set(self.tools) - MODULES.keys()
        if unknown:
            raise ValueError(f"Unknown profile modules: {', '.join(sorted(unknown))}")
        object.__setattr__(
            self,
            "tools",
            MappingProxyType(
                {module: None if names is None else frozenset(names) for module, names in self.tools.items()}
            ),
        )


_PROFILES = {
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
    "full": ProfileSpec(dict.fromkeys(MODULES)),
    **{name: ProfileSpec({name: None}) for name in MODULES},
}
# Preserve existing profile spellings while replacing broad module bundles.
_PROFILES.update({"minimal": _PROFILES["overview"], "equities": _PROFILES["research"], "quant": _PROFILES["portfolio"]})
PROFILES: Mapping[str, ProfileSpec] = MappingProxyType(_PROFILES)
del _PROFILES
PROFILE_SERVICE_NAMES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {name: tuple(spec.tools) for name, spec in PROFILES.items()}
)
PROFILE_NAMES = frozenset(PROFILES)
DEFAULT_PROFILE = "full"


@dataclass(frozen=True)
class ModuleSelection:
    """The tool and provider constraints for one service before it is imported."""

    name: str
    tools: frozenset[str] | None
    providers: frozenset[str]


def selected_modules(profile: str, modules: str = "") -> tuple[str, ...]:
    """Resolve a profile or explicit comma-separated module list, failing on typos."""
    profile = profile.strip().lower().replace("-", "_")
    if profile not in PROFILE_NAMES:
        raise ValueError(f"Invalid profile '{profile}'. Must be one of: {', '.join(sorted(PROFILE_NAMES))}")
    if not modules.strip():
        return tuple(PROFILES[profile].tools)
    names = tuple(dict.fromkeys(name.strip().lower().replace("-", "_") for name in modules.split(",")))
    if any(name not in MODULES for name in names):
        raise ValueError(f"Invalid modules '{modules}'. Must be chosen from: {', '.join(MODULES)}")
    return names


def selected_providers(providers: str = "all") -> frozenset[str]:
    """Resolve provider filtering independently of workflow and module selection."""
    if providers.strip().lower() == "all":
        return PROVIDER_NAMES
    names = frozenset(name.strip().lower() for name in providers.split(","))
    if not names or not names <= PROVIDER_NAMES:
        raise ValueError(
            f"Invalid providers '{providers}'. Must be 'all' or chosen from: {', '.join(sorted(PROVIDER_NAMES))}"
        )
    return names


def select_surface(
    profile: str = DEFAULT_PROFILE, modules: str = "", providers: str = "all"
) -> tuple[ModuleSelection, ...]:
    """Apply workflow, explicit module override, then provider filtering.

    Only selected providers require dependency preflight. Workflow subsets can
    select WSJ tools from a mixed service without loading or requiring Yahoo.
    Tool names are checked against service declarations before publication.
    """
    module_names = selected_modules(profile, modules)
    profile = profile.strip().lower().replace("-", "_")
    provider_names = selected_providers(providers)
    selections = []
    for name in module_names:
        tools = None if modules.strip() else PROFILES[profile].tools[name]
        if tools is None:
            required = module_sources(name) & provider_names
        else:
            tools = frozenset(tool for tool in tools if set(tool_sources(name, tool)) & provider_names)
            required = frozenset(
                source for tool in tools for source in tool_sources(name, tool) if source in provider_names
            )
        if required:
            selections.append(ModuleSelection(name, tools, required))
    if not selections:
        raise ValueError("The selected modules and providers have no tools in common")
    return tuple(selections)
