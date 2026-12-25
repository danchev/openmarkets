"""Resources shared by explicit MCP adapters, separate from tool publication."""

from functools import lru_cache
from typing import Any, Callable, ParamSpec, TypeVar, get_type_hints

from curl_cffi.requests import Session
from pydantic import TypeAdapter

from openmarkets.core.cache import TTLCache, cached
from openmarkets.core.concurrency import gather
from openmarkets.core.http import get_session
from openmarkets.core.registry import get_registry
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.sources import select_source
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

    def __init__(self, *, runtime: ProviderRuntime | None = None, session: "Session | None" = None):
        self._runtime = runtime
        self._session = session
        self._result_cache = runtime.cache if runtime is not None else TTLCache()

    @property
    def runtime(self) -> ProviderRuntime | None:
        """The server runtime given at construction; None for direct Python use."""
        return self._runtime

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
        registry = self._runtime.catalog.registry if self._runtime is not None else get_registry()
        port = registry.routed_port(tool_name)
        if port is None:
            raise ValueError(f"{tool_name} is not a multi-source tool")
        return select_source(port, source, self._runtime, subject=tool_name)

    def gather(self, calls: dict[str, Callable[[], Any]]) -> dict[str, Any]:
        """Execute an aggregate under its server's capacity and deadline."""
        return self._runtime.execution.gather(calls) if self._runtime is not None else gather(calls)


def _publishable(operation: Callable[..., Any]) -> Callable[[Any], bool]:
    """Whether a result can be sent as the operation's declared return type.

    The SDK converts results after the operation, and so the cache, has
    finished. A result it will refuse must not be stored, or every retry would
    fail until the entry expires. Such a result is still returned, so that the
    SDK reports the failure.
    """

    @lru_cache(maxsize=1)
    def adapter() -> TypeAdapter[Any] | None:
        try:
            declared = get_type_hints(operation, include_extras=True).get("return", Any)
            return TypeAdapter(declared)
        except Exception:
            return None  # Without a usable declaration there is nothing to compare with.

    def publishable(result: Any) -> bool:
        declared = adapter()
        if declared is None:
            return True
        try:
            # What the client receives must satisfy the type: NaN, for one, is sent as null.
            declared.validate_json(
                declared.dump_json(result, by_alias=True, warnings="error"), by_alias=True, by_name=True
            )
        except (ValueError, TypeError):
            return False
        return True

    return publishable


def service_cached(ttl: float = 300.0) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Cache an MCP operation within its adapter's construction-time resources.

    Only plain functions can be cached, and only results that satisfy the
    declared return type are stored.
    """

    def decorate(operation: Callable[_P, _R]) -> Callable[_P, _R]:
        return cached(ttl=ttl, cache_for=lambda owner: owner.result_cache, cacheable=_publishable(operation))(operation)

    return decorate
