"""Resources owned by one server rather than by the Python process."""

from __future__ import annotations

import math
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from curl_cffi.requests import Session

from openmarkets.core.cache import TTLCache
from openmarkets.core.concurrency import ExecutionPool
from openmarkets.core.profiles import PROVIDER_NAMES


class ProviderRuntime:
    """Own a lazy provider session, cache, and bounded execution pool.

    Closing a runtime is idempotent and never closes resources from another
    server. Injected sessions remain owned by their caller. No network I/O is
    performed during construction or schema export.
    """

    def __init__(
        self, timeout: float = 5.0, *, session: Session | None = None, providers: frozenset[str] = PROVIDER_NAMES
    ):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Provider timeout must be positive")
        if not providers or not providers <= PROVIDER_NAMES:
            raise ValueError("Runtime providers must be a nonempty supported selection")
        self._providers = frozenset(providers)
        self.timeout = timeout
        self.started_at = time.monotonic()
        self.cache = TTLCache()
        self.execution = ExecutionPool(timeout=max(timeout * 3, 1.0))
        self._session = session
        self._owns_session = session is None
        self._lock = threading.Lock()
        self._closed = False

    @property
    def providers(self) -> frozenset[str]:
        """Enabled sources stay fixed with the server schema and cache identity."""
        return self._providers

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
