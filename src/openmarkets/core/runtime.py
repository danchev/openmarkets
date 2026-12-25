"""Resources owned by one server rather than by the Python process."""

from __future__ import annotations

import math
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from curl_cffi.requests import Session

from openmarkets.core.cache import TTLCache
from openmarkets.core.catalog import ServerCatalog, resolve_catalog
from openmarkets.core.concurrency import ExecutionPool


class ProviderRuntime:
    """Own a lazy provider session, cache, and bounded execution pool.

    Closing a runtime is idempotent and never closes resources from another
    server. Injected sessions remain owned by their caller. No network I/O is
    performed during construction or schema export.
    """

    def __init__(
        self,
        timeout: float = 5.0,
        *,
        session: Session | None = None,
        providers: frozenset[str] | None = None,
        catalog: ServerCatalog | None = None,
    ):
        """Bind resources to one resolved catalog.

        A server passes its catalog. Direct callers may name ``providers``
        instead, or omit both to enable every provider that is installed. Both
        of those resolve against the process registry; a catalog resolved from
        another registry keeps that registry for everything bound to this runtime.
        """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Provider timeout must be positive")
        if catalog is None:
            if providers is not None and not providers:
                raise ValueError("Runtime providers must be a nonempty supported selection")
            try:
                catalog = resolve_catalog(
                    providers="all" if providers is None else ",".join(sorted(providers)), allow_empty=True
                )
            except ValueError as exc:
                raise ValueError(f"Runtime providers must be a nonempty supported selection: {exc}") from exc
            # The selection is parsed as text there; "all" or "sec,yahoo" is not the name of a provider.
            if providers is not None and catalog.enabled != providers:
                raise ValueError(
                    f"Runtime providers must be a nonempty supported selection: {sorted(providers)} are not provider names"
                )
        elif providers is not None:
            raise ValueError("Pass either providers or a catalog, not both")
        self._catalog = catalog
        self.timeout = timeout
        self.started_at = time.monotonic()
        self.cache = TTLCache()
        self.execution = ExecutionPool(timeout=max(timeout * 3, 1.0))
        self._session = session
        self._owns_session = session is None
        self._lock = threading.Lock()
        self._closed = False

    @property
    def catalog(self) -> ServerCatalog:
        """The resolved tool surface; fixed with the server schema and cache identity."""
        return self._catalog

    @property
    def providers(self) -> frozenset[str]:
        """Enabled providers of the catalog."""
        return self._catalog.enabled

    def uses_session(self, session: Session) -> bool:
        """Check an existing transport's identity without creating a lazy session."""
        with self._lock:
            return not self._closed and self._session is session

    @property
    def session(self) -> Session:
        with self._lock:
            if self._closed:
                raise RuntimeError("Provider runtime is closed")
            if self._session is None:
                from curl_cffi.requests import Session

                self._session = Session(impersonate="chrome", timeout=self.timeout)
            return self._session

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        # A draining worker may still resolve the session. Never hold the
        # session mutex while waiting for it, or shutdown can deadlock.
        self.execution.close()
        self.cache.clear()
        with self._lock:
            if self._owns_session and self._session is not None:
                self._session.close()
