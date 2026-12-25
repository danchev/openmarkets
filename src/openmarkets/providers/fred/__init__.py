"""FRED macroeconomic data provider plugin."""

from openmarkets.core.registry import (
    ProviderPlugin,
    ServiceContribution,
)

# Every published tool is declared here, so ownership conflicts between
# providers are found before any service is imported.
plugin = ProviderPlugin(
    name="fred",
    description="FRED: macroeconomic series; observation dates and frequencies vary by series.",
    requires=("curl_cffi",),
    install_hint="openmarkets",
    services=(
        ServiceContribution(
            "macroeconomics",
            "openmarkets.providers.fred.service:MacroeconomicsService",
            tools=(
                "get_cpi_inflation",
                "get_employment_indicators",
                "get_financial_stress_and_credit_spreads",
                "get_gdp_growth",
                "get_inflation_expectations",
                "get_interest_rates_telemetry",
                "get_macroeconomic_series",
                "get_money_supply_and_fed_balance_sheet",
                "get_pce_inflation",
            ),
        ),
    ),
)
