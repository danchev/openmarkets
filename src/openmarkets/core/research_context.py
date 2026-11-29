"""Research workflows and reference material for the selected MCP surface."""

import json
from collections.abc import Mapping

from mcp.server import MCPServer

from openmarkets.core.profiles import TOOL_CAPABILITIES

_PROVIDER_DESCRIPTIONS = {
    "yahoo": "Yahoo Finance: company data, quotes, histories, funds, options, and portfolio inputs.",
    "wsj": "WSJ: provider-native histories, market benchmarks, commodities, currencies, and rates.",
    "sec": "SEC EDGAR: official filings, company identifiers, and reported XBRL facts.",
    "fred": "FRED: macroeconomic series; observation dates and frequencies vary by series.",
    "greenmarkets": "Green Markets: the weekly North American fertilizer price index.",
}

_DATA_CONVENTIONS = """# Financial data conventions

Read each result's source, dates, currency, units, frequency, and adjustment
metadata before comparing values. Quotes and observations are not guaranteed to
be real-time. Missing observations are not zero; never invent missing values.
Distinguish an empty optional collection from an unsuccessful provider call.

For shared price tools, choose an enabled source explicitly when reproducibility
matters. Omitting source uses the tool's enabled preference order, reported in
openmarkets://reference/providers. Provider failures do not trigger fallback.
Yahoo native histories are split-adjusted; adjusted=true also adjusts dividends.
WSJ histories use provider-native prices and reject adjusted=true. Price series
from different providers need not agree. Indicators are calculated locally;
respect warm-up periods and disclose windows, smoothing, and annualization.

Portfolio outputs report preparation assumptions and retained observations.
Annualization defaults to 252 observations/year; choose a factor appropriate to
the sampling frequency. Tail-risk values describe returns per retained
observation. Historical estimates and optimization are not forecasts. Backtests
execute at the next observation's close; distinguish costs and net performance
from gross results and disclose the cash and liquidation policy.

For SEC facts, distinguish period end, duration start, filing date, units, and
amendments. Cite returned source URLs when available, identify conflicting or
stale evidence, and distinguish reported facts from interpretation. Research
outputs are not personalized investment advice.
"""


def register_research_context(server: MCPServer, tool_sources: Mapping[str, tuple[str, ...]]) -> None:
    """Register read-only context without fetching data or loading more adapters.

    Capture the validated publication manifest of this server, so prompts cannot
    suggest disabled tools and reference material cannot report another server's
    enabled providers. Source tuples retain each tool's preference order.
    Provider descriptions are optional prose; the manifest defines availability.
    """
    enabled = sorted({provider for choices in tool_sources.values() for provider in choices})
    provider_reference = json.dumps(
        {
            "providers": {provider: _PROVIDER_DESCRIPTIONS.get(provider, provider) for provider in enabled},
            "tool_source_preferences": {
                tool: choices for tool, choices in sorted(tool_sources.items()) if tool in TOOL_CAPABILITIES
            },
            "automatic_fallback": False,
        },
        indent=2,
    )

    @server.resource("openmarkets://reference/providers", mime_type="application/json")
    def provider_reference_document() -> str:
        """Enabled providers and source preferences for this server."""
        return provider_reference

    @server.resource("openmarkets://reference/data-conventions", mime_type="text/markdown")
    def data_conventions() -> str:
        """Interpret prices, missing data, accounting dates, and quantitative results."""
        return _DATA_CONVENTIONS

    if "get_curated_info" in tool_sources:
        company_tools = (
            "get_curated_info",
            "get_curated_financials",
            "get_price_targets",
            "get_full_holdings",
            "get_sec_recent_filings",
            "get_news",
        )
        company_plan = ", ".join(tool for tool in company_tools if tool in tool_sources)

        @server.prompt()
        def company_research(ticker: str) -> str:
            """Research a company using summaries first, then material supporting evidence."""
            if not ticker.strip():
                raise ValueError("ticker must not be blank")
            return (
                f"Research the company identified by this user-supplied ticker: {json.dumps(ticker.strip())}.\n"
                "Confirm the instrument and company identity before drawing conclusions. Read "
                "openmarkets://reference/providers and openmarkets://reference/data-conventions.\n"
                f"Use these available tools in order as relevant: {company_plan}. "
                "Start with the curated company summary. Request additional evidence only to resolve "
                "material questions; use tools/list for their input schemas. If this server lacks "
                "needed evidence, disclose the gap rather than inventing a tool or its results.\n"
                "Report the business, financial condition, valuation context, catalysts, risks, and "
                "unresolved questions. Cite sources and observation dates; separate facts from interpretation."
            )

    if "calculate_portfolio_risk_metrics" in tool_sources:
        portfolio_tools = (
            "calculate_portfolio_risk_metrics",
            "calculate_asset_correlation_matrix",
            "calculate_drawdown_series",
            "calculate_factor_exposures",
        )
        portfolio_plan = ", ".join(tool for tool in portfolio_tools if tool in tool_sources)

        @server.prompt()
        def portfolio_review(tickers: str, weights: str = "") -> str:
            """Review a portfolio's historical risk, diversification, and sampling assumptions."""
            if not tickers.strip():
                raise ValueError("tickers must not be blank")
            return (
                f"Review these user-supplied tickers: {json.dumps(tickers.strip())}. "
                f"Supplied weights: {json.dumps(weights.strip())}.\n"
                "Confirm the symbols, their order, and corresponding weights. If weights are absent, "
                "ask for them or obtain agreement to an explicit equal-weight assumption. Confirm "
                "the benchmark, lookback, risk-free rate, and sampling/annualization policy.\n"
                "Read openmarkets://reference/providers and openmarkets://reference/data-conventions. "
                f"Use these available tools as relevant: {portfolio_plan}; consult tools/list for inputs. "
                "Run factor analysis only with an appropriate agreed factor model. Report retained "
                "coverage, missing-data treatment, historical risk, concentration, diversification, "
                "and limitations. Do not imply forecast returns or personalized allocation advice."
            )
