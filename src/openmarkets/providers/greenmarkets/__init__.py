"""Green Markets fertilizer index provider plugin."""

from openmarkets.core.registry import (
    ProviderPlugin,
    ServiceContribution,
)

# Every published tool is declared here, so ownership conflicts between
# providers are found before any service is imported.
plugin = ProviderPlugin(
    name="greenmarkets",
    description="Green Markets: the weekly North American fertilizer price index.",
    requires=("curl_cffi",),
    install_hint="openmarkets",
    services=(
        ServiceContribution(
            "commodities",
            "openmarkets.providers.greenmarkets.service:FertilizerService",
            tools=("get_fertilizer_price_index",),
        ),
    ),
)
