"""Service layer for the Green Markets fertilizer price index."""

from curl_cffi.requests import Session

from openmarkets.core.provider import validate_provider_resources
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.providers.greenmarkets.repository import GreenMarketsRepository
from openmarkets.schemas.commodities import FertilizerIndexSeries
from openmarkets.services.adapter import ServiceAdapter, service_cached
from openmarkets.services.utils import tool


class FertilizerService(ServiceAdapter):
    """Publish the Green Markets benchmark within the commodities module."""

    def __init__(
        self,
        repository: GreenMarketsRepository | None = None,
        *,
        session: "Session | None" = None,
        runtime: ProviderRuntime | None = None,
    ) -> None:
        super().__init__(runtime=runtime, session=session)
        self._repository = validate_provider_resources(
            repository if repository is not None else GreenMarketsRepository(session=session, runtime=runtime),
            runtime=runtime,
            session=session,
        )

    @property
    def repository(self) -> GreenMarketsRepository:
        """The dependency selected at construction; create a new service to replace it."""
        return self._repository

    @tool
    @service_cached(ttl=600.0)
    def get_fertilizer_price_index(self) -> FertilizerIndexSeries:
        """Retrieve Green Markets North American Fertilizer Price Index timeseries.

        Benchmark weekly index published by Green Markets / Bloomberg / Dow Jones tracking raw agricultural input costs.

        Returns:
            FertilizerIndexSeries with latest price index and historical observations.
        """
        return self.repository.get_fertilizer_index()
