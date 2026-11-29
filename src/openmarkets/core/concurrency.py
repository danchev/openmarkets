"""Bounded execution for aggregate tools' blocking provider calls.

Threads overlap I/O where providers permit concurrency; provider-specific
gates such as Yahoo's session lock may still serialize acquisition. Aggregate
deadlines bound waiting, while running requests finish under transport limits.
"""

import atexit
import math
import threading
import time
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from typing import Any, Callable


class ExecutionPool:
    """Own bounded blocking work with a deadline covering queueing and execution.

    Saturated pools reject work immediately. On failure, queued work is
    cancelled; running HTTP requests finish under their transport timeouts.
    If multiple operations fail, the first failing input in insertion order
    among the observed completed operations determines the reported error.
    """

    def __init__(self, workers: int = 16, capacity: int = 32, timeout: float = 30.0):
        if workers < 1 or capacity < workers or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Require positive workers/timeout and capacity >= workers")
        self.timeout = timeout
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="openmarkets-provider")
        self._slots = threading.BoundedSemaphore(capacity)
        self._closed = False

    def gather(self, calls: dict[str, Callable[[], Any]]) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("Provider execution pool is closed")
        if not calls:
            return {}
        deadline = time.monotonic() + self.timeout
        futures: dict[str, Future[Any]] = {}
        try:
            for key, call in calls.items():
                if not self._slots.acquire(blocking=False):
                    raise TimeoutError("Provider execution capacity is exhausted; retry later")
                try:
                    future = self._executor.submit(call)
                except BaseException:
                    self._slots.release()
                    raise
                future.add_done_callback(lambda _future: self._slots.release())
                futures[key] = future
            done, pending = wait(
                futures.values(), timeout=max(0.0, deadline - time.monotonic()), return_when=FIRST_EXCEPTION
            )
            for future in futures.values():
                if future in done and (exception := future.exception()) is not None:
                    raise exception
            if pending:
                raise TimeoutError("Provider execution exceeded its aggregate deadline")
            return {key: future.result() for key, future in futures.items()}
        finally:
            for future in futures.values():
                if not future.done():
                    future.cancel()

    def close(self) -> None:
        """Cancel queued work and drain running calls before releasing transport resources."""
        self._closed = True
        self._executor.shutdown(wait=True, cancel_futures=True)


_default_pool: ExecutionPool | None = None
_lock = threading.Lock()


def get_pool() -> ExecutionPool:
    """Compatibility default for direct Python callers without a server runtime."""
    global _default_pool
    with _lock:
        if _default_pool is None:
            _default_pool = ExecutionPool()
        return _default_pool


def get_executor() -> ThreadPoolExecutor:
    """Compatibility access to the raw executor; submissions bypass pool limits.

    Use gather() for bounded named work. Servers own separate execution pools.
    """
    return get_pool()._executor


def shutdown_executor() -> None:
    """Drain the direct-call pool; independent server pools are unaffected."""
    global _default_pool
    with _lock:
        pool, _default_pool = _default_pool, None
    if pool is not None:
        pool.close()


atexit.register(shutdown_executor)


def gather(calls: dict[str, Callable[[], Any]]) -> dict[str, Any]:
    """Run named operations using the bounded direct-call pool.

    Capacity exhaustion and the 30-second aggregate deadline raise TimeoutError.
    Pending tasks are cancelled on failure; already running I/O finishes under
    its transport timeout. For simultaneous failures, input order selects among
    the observed completed failures. Servers use their own ExecutionPool.
    """
    return get_pool().gather(calls)
