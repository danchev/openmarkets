"""SEC EDGAR provider plugin."""

from openmarkets.core.registry import (
    ProviderPlugin,
    ServiceContribution,
)

# Every published tool is declared here, so ownership conflicts between
# providers are found before any service is imported.
plugin = ProviderPlugin(
    name="sec",
    description="SEC EDGAR: official filings, company identifiers, and reported XBRL facts.",
    requires=("curl_cffi",),
    install_hint="openmarkets",
    services=(
        ServiceContribution(
            "sec",
            "openmarkets.providers.sec.service:SECService",
            tools=(
                "get_sec_10k_annual_filings",
                "get_sec_10q_quarterly_filings",
                "get_sec_8k_material_events",
                "get_sec_cik_lookup",
                "get_sec_company_profile",
                "get_sec_insider_form4_filings",
                "get_sec_recent_filings",
                "get_sec_xbrl_company_facts",
                "get_sec_xbrl_concept_timeseries",
            ),
        ),
    ),
)
