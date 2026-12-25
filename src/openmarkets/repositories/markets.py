"""Deprecated: the market repositories moved to their provider packages."""

from typing import TYPE_CHECKING

from openmarkets._compat import moved_attributes

if TYPE_CHECKING:
    from openmarkets.providers.wsj.repositories.markets import WSJMarketsRepository as WSJMarketsRepository
    from openmarkets.providers.yahoo.repositories.markets import YAHOO_BENCHMARKS as BENCHMARKS
    from openmarkets.providers.yahoo.repositories.markets import (
        YFinanceMarketsRepository as YFinanceMarketsRepository,
    )

__all__ = ["BENCHMARKS", "WSJMarketsRepository", "YFinanceMarketsRepository"]

if not TYPE_CHECKING:  # Type checkers would otherwise accept any name from this module.
    __getattr__ = moved_attributes(
        __name__,
        {
            "BENCHMARKS": "openmarkets.providers.yahoo.repositories.markets:YAHOO_BENCHMARKS",
            "YFinanceMarketsRepository": "openmarkets.providers.yahoo.repositories.markets",
            "WSJMarketsRepository": "openmarkets.providers.wsj.repositories.markets",
        },
    )
