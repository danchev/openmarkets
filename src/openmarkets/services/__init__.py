"""Service framework and the routed services owned by the core package.

Provider services live with their provider under ``openmarkets.providers``.
Their historical names remain importable from here and are resolved on demand,
so importing this package loads no provider.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

# Type checkers resolve the names statically; at run time they load on demand.
if TYPE_CHECKING:
    from openmarkets.providers.fred.service import MacroeconomicsService as MacroeconomicsService
    from openmarkets.providers.greenmarkets.service import FertilizerService as FertilizerService
    from openmarkets.providers.sec.service import SECService as SECService
    from openmarkets.providers.wsj.services.commodities import CommoditiesService as CommoditiesService
    from openmarkets.providers.wsj.services.fixed_income import FixedIncomeService as FixedIncomeService
    from openmarkets.providers.wsj.services.forex import ForexService as ForexService
    from openmarkets.providers.yahoo.services.analysis import AnalysisService as AnalysisService
    from openmarkets.providers.yahoo.services.crypto import CryptoService as CryptoService
    from openmarkets.providers.yahoo.services.financials import FinancialsService as FinancialsService
    from openmarkets.providers.yahoo.services.funds import FundsService as FundsService
    from openmarkets.providers.yahoo.services.holdings import HoldingsService as HoldingsService
    from openmarkets.providers.yahoo.services.markets import MarketsService as MarketsService
    from openmarkets.providers.yahoo.services.options import OptionsService as OptionsService
    from openmarkets.providers.yahoo.services.portfolio import PortfolioService as PortfolioService
    from openmarkets.providers.yahoo.services.screener import ScreenerService as ScreenerService
    from openmarkets.providers.yahoo.services.sector_industry import SectorIndustryService as SectorIndustryService
    from openmarkets.providers.yahoo.services.stock import StockService as StockService
    from openmarkets.services.history import PriceHistoryService as PriceHistoryService
    from openmarkets.services.indices import MarketIndexService as MarketIndexService
    from openmarkets.services.technical_analysis import TechnicalAnalysisService as TechnicalAnalysisService

_SERVICES = {
    "AnalysisService": "openmarkets.providers.yahoo.services.analysis",
    "CommoditiesService": "openmarkets.providers.wsj.services.commodities",
    "CryptoService": "openmarkets.providers.yahoo.services.crypto",
    "FertilizerService": "openmarkets.providers.greenmarkets.service",
    "FinancialsService": "openmarkets.providers.yahoo.services.financials",
    "FixedIncomeService": "openmarkets.providers.wsj.services.fixed_income",
    "ForexService": "openmarkets.providers.wsj.services.forex",
    "FundsService": "openmarkets.providers.yahoo.services.funds",
    "HoldingsService": "openmarkets.providers.yahoo.services.holdings",
    "MacroeconomicsService": "openmarkets.providers.fred.service",
    "MarketIndexService": "openmarkets.services.indices",
    "MarketsService": "openmarkets.providers.yahoo.services.markets",
    "OptionsService": "openmarkets.providers.yahoo.services.options",
    "PortfolioService": "openmarkets.providers.yahoo.services.portfolio",
    "PriceHistoryService": "openmarkets.services.history",
    "SECService": "openmarkets.providers.sec.service",
    "ScreenerService": "openmarkets.providers.yahoo.services.screener",
    "SectorIndustryService": "openmarkets.providers.yahoo.services.sector_industry",
    "StockService": "openmarkets.providers.yahoo.services.stock",
    "TechnicalAnalysisService": "openmarkets.services.technical_analysis",
}

# A literal, so type checkers and star imports see the same names as _SERVICES.
__all__ = [
    "AnalysisService",
    "CommoditiesService",
    "CryptoService",
    "FertilizerService",
    "FinancialsService",
    "FixedIncomeService",
    "ForexService",
    "FundsService",
    "HoldingsService",
    "MacroeconomicsService",
    "MarketIndexService",
    "MarketsService",
    "OptionsService",
    "PortfolioService",
    "PriceHistoryService",
    "SECService",
    "ScreenerService",
    "SectorIndustryService",
    "StockService",
    "TechnicalAnalysisService",
]


def __getattr__(name: str) -> Any:
    if name in _SERVICES:
        service_class = getattr(import_module(_SERVICES[name]), name)
        globals()[name] = service_class
        return service_class
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
