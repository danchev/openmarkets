"""MCP adapter types, imported on demand to isolate optional providers."""

from typing import TYPE_CHECKING

from openmarkets.core.profiles import MODULES, load_service

if TYPE_CHECKING:
    from openmarkets.services.analysis import AnalysisService
    from openmarkets.services.assetfeed import AssetFeedService
    from openmarkets.services.commodities import CommoditiesService
    from openmarkets.services.crypto import CryptoService
    from openmarkets.services.financials import FinancialsService
    from openmarkets.services.fixed_income import FixedIncomeService
    from openmarkets.services.forex import ForexService
    from openmarkets.services.funds import FundsService
    from openmarkets.services.holdings import HoldingsService
    from openmarkets.services.macroeconomics import MacroeconomicsService
    from openmarkets.services.markets import MarketsService
    from openmarkets.services.options import OptionsService
    from openmarkets.services.portfolio import PortfolioService
    from openmarkets.services.screener import ScreenerService
    from openmarkets.services.sec import SECService
    from openmarkets.services.sector_industry import SectorIndustryService
    from openmarkets.services.stock import StockService
    from openmarkets.services.technical_analysis import TechnicalAnalysisService

__all__ = [
    "AnalysisService",
    "AssetFeedService",
    "CommoditiesService",
    "CryptoService",
    "FinancialsService",
    "FixedIncomeService",
    "ForexService",
    "FundsService",
    "HoldingsService",
    "MacroeconomicsService",
    "MarketsService",
    "OptionsService",
    "PortfolioService",
    "SECService",
    "ScreenerService",
    "SectorIndustryService",
    "StockService",
    "TechnicalAnalysisService",
]


def __getattr__(name: str):
    for module_name, specification in MODULES.items():
        if name == specification.service_class:
            service_class = load_service(module_name)
            globals()[name] = service_class
            return service_class
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
