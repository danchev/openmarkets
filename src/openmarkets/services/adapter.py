"""Resources shared by explicit MCP adapters, separate from tool publication."""

from typing import Any, Callable, ParamSpec, TypeVar, cast

from curl_cffi.requests import Session

from openmarkets.core.cache import TTLCache, cached
from openmarkets.core.concurrency import gather
from openmarkets.core.http import get_session
from openmarkets.core.profiles import PROVIDER_NAMES, TOOL_CAPABILITIES
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.schemas.history import PriceSource
from openmarkets.services.utils import ToolRegistrationMixin

_P = ParamSpec("_P")
_R = TypeVar("_R")


class ServiceAdapter(ToolRegistrationMixin):
    """Keep construction-time resources stable for the adapter's lifetime.

    A new adapter gets a new cache identity. Replacing dependencies means creating
    a new adapter, so reads never inspect dependencies or invalidate another
    adapter's entries. Sessions and runtimes are borrowed from their owner.
    """

    def __init__(self, *, runtime: ProviderRuntime | None = None, session: Session | None = None):
        self._runtime = runtime
        self._session = session
        self._result_cache = runtime.cache if runtime is not None else TTLCache()

    @property
    def result_cache(self) -> TTLCache:
        return self._result_cache

    @property
    def session(self) -> Session:
        """Resolve the borrowed session lazily, falling back for direct Python use."""
        if self._session is not None:
            return self._session
        return self._runtime.session if self._runtime is not None else get_session()

    def resolve_source(self, tool_name: str, source: PriceSource | None = None) -> PriceSource:
        """Choose an enabled source once; never switch providers after a failure."""
        available = TOOL_CAPABILITIES[tool_name].sources
        enabled = self._runtime.providers if self._runtime is not None else PROVIDER_NAMES
        if source is not None:
            if source not in available or source not in enabled:
                raise ValueError(f"Source '{source}' is not enabled for {tool_name}")
            return source
        for preferred in available:
            if preferred in enabled:
                return cast(PriceSource, preferred)
        raise ValueError(f"No enabled source supports {tool_name}")

    def gather(self, calls: dict[str, Callable[[], Any]]) -> dict[str, Any]:
        """Execute an aggregate under its server's capacity and deadline."""
        return self._runtime.execution.gather(calls) if self._runtime is not None else gather(calls)


def service_cached(ttl: float = 300.0) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Cache an MCP operation within its adapter's construction-time resources."""
    return cached(ttl=ttl, cache_for=lambda owner: owner.result_cache)
