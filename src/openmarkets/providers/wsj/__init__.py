"""WSJ market data provider plugin."""

from openmarkets.core.registry import (
    MARKET_INDICES_PORT,
    PRICE_HISTORY_PORT,
    ProviderPlugin,
    ServiceContribution,
    SourceContribution,
)

# Every published tool is declared here, so ownership conflicts between
# providers are found before any service is imported.
plugin = ProviderPlugin(
    name="wsj",
    description="WSJ: provider-native histories, market benchmarks, commodities, currencies, and rates.",
    requires=("curl_cffi",),
    install_hint="openmarkets",
    services=(
        ServiceContribution(
            "commodities",
            "openmarkets.providers.wsj.services.commodities:CommoditiesService",
            tools=(
                "get_agriculture_prices",
                "get_commodity_history",
                "get_commodity_quote",
                "get_energy_prices",
                "get_livestock_prices",
                "get_metals_prices",
                "get_softs_prices",
            ),
        ),
        ServiceContribution(
            "fixed_income",
            "openmarkets.providers.wsj.services.fixed_income:FixedIncomeService",
            tools=(
                "get_global_sovereign_yields",
                "get_treasury_yield_curve",
                "get_treasury_yield_history",
            ),
        ),
        ServiceContribution(
            "forex",
            "openmarkets.providers.wsj.services.forex:ForexService",
            tools=(
                "get_dollar_index_dxy",
                "get_forex_history",
                "get_forex_quote",
                "get_major_currencies",
            ),
        ),
    ),
    sources=(
        SourceContribution(
            PRICE_HISTORY_PORT, "openmarkets.providers.wsj.repositories.history:WSJHistoryRepository", priority=50
        ),
        SourceContribution(
            MARKET_INDICES_PORT, "openmarkets.providers.wsj.repositories.markets:WSJMarketsRepository", priority=100
        ),
    ),
)
