"""Compatibility import for the provider-neutral technical-analysis repository.

New callers should use TechnicalIndicatorRepository. The historical Yahoo name
prefers Yahoo when enabled; all computations share the routed contract.
"""

from openmarkets.repositories.indicators import TechnicalIndicatorRepository

YFinanceTechnicalAnalysisRepository = TechnicalIndicatorRepository
