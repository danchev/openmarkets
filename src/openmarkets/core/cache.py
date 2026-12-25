"""In-memory thread-safe TTL cache for OpenMarkets.

Provides a lightweight time-to-live caching mechanism to protect upstream
Yahoo Finance endpoints against repetitive queries and rate-limiting.
"""

from __future__ import annotations

import copy
import functools
import inspect
import math
import threading
import time
import uuid
import weakref
from collections.abc import Mapping
from datetime import date
from enum import Enum
from typing import Any, Callable, ParamSpec, TypeVar, cast

_P = ParamSpec("_P")
_R = TypeVar("_R")


class TTLCache:
    """Thread-safe in-memory cache with time-to-live expiration."""

    def __init__(self, default_ttl: float = 300.0, maxsize: int = 1024) -> None:
        if not math.isfinite(default_ttl) or default_ttl <= 0:
            raise ValueError("default_ttl must be greater than zero")
        if maxsize <= 0:
            raise ValueError("maxsize must be greater than zero")
        self._default_ttl = default_ttl
        self._maxsize = maxsize
        self._cache: dict[str, tuple[Any, float]] = {}
        self._lock = threading.RLock()
        # Reentrant stripes bound coordination memory and permit nested cached
        # calls on the same thread. Unrelated caches never share these locks.
        self._single_flight_locks = tuple(threading.RLock() for _ in range(64))

    def get_or_compute(
        self,
        key: str,
        compute: Callable[[], _R],
        ttl: float | None = None,
        cacheable: Callable[[_R], bool] | None = None,
    ) -> _R:
        """Coalesce concurrent misses within this cache.

        Failures, None, and results that ``cacheable`` declines are returned but not cached.
        """
        value = self.get(key)
        if value is not None:
            return value
        stripe = self._single_flight_locks[hash(key) % len(self._single_flight_locks)]
        with stripe:
            value = self.get(key)
            if value is not None:
                return value
            result = compute()
            if result is not None and (cacheable is None or cacheable(result)):
                self.set(key, result, ttl=ttl)
            return result

    def get(self, key: str) -> Any | None:
        """Retrieve a value from the cache if present and not expired."""
        with self._lock:
            if key not in self._cache:
                return None
            value, expires_at = self._cache[key]
            if time.monotonic() > expires_at:
                del self._cache[key]
                return None
            return copy.deepcopy(value)

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        """Store a value in the cache with a specified TTL."""
        ttl_seconds = ttl if ttl is not None else self._default_ttl
        if not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError("ttl must be greater than zero")
        expires_at = time.monotonic() + ttl_seconds
        with self._lock:
            if len(self._cache) >= self._maxsize and key not in self._cache:
                now = time.monotonic()
                expired_keys = [k for k, (_, exp) in self._cache.items() if now > exp]
                for k in expired_keys:
                    del self._cache[k]
                if len(self._cache) >= self._maxsize:
                    oldest_key = next(iter(self._cache))
                    del self._cache[oldest_key]
            self._cache[key] = (copy.deepcopy(value), expires_at)

    def clear(self) -> None:
        """Clear all entries from the cache."""
        with self._lock:
            self._cache.clear()

    def __len__(self) -> int:
        with self._lock:
            now = time.monotonic()
            expired_keys = [key for key, (_, expires_at) in self._cache.items() if now > expires_at]
            for key in expired_keys:
                del self._cache[key]
            return len(self._cache)


_GLOBAL_CACHE = TTLCache(default_ttl=300.0)
_INSTANCE_TOKENS: dict[int, tuple[weakref.ReferenceType[Any], str]] = {}
_INSTANCE_ID_LOCK = threading.RLock()


def get_global_cache() -> TTLCache:
    """Get the global TTL cache instance."""
    return _GLOBAL_CACHE


def _cache_key_part(obj: Any) -> str:
    """Canonical value identity; opaque owners get external weak identity tokens.

    No class-name heuristics or mutations of application objects participate in
    the key. Weak references prevent retained owners and recycled-address hits.
    """
    if isinstance(obj, Enum):
        return _cache_key_part(obj.value)
    if obj is None or isinstance(obj, (str, bytes, int, float, bool)):
        return repr(obj)
    if isinstance(obj, date):
        return f"{type(obj).__name__}:{obj.isoformat()}"
    if isinstance(obj, Mapping):
        return repr(sorted((_cache_key_part(k), _cache_key_part(v)) for k, v in obj.items()))
    if isinstance(obj, (list, tuple)):
        return f"{type(obj).__name__}:" + repr([_cache_key_part(v) for v in obj])
    identity = id(obj)
    with _INSTANCE_ID_LOCK:
        existing = _INSTANCE_TOKENS.get(identity)
        if existing is not None and existing[0]() is obj:
            return existing[1]
        token = uuid.uuid4().hex

        def remove(_reference):
            with _INSTANCE_ID_LOCK:
                _INSTANCE_TOKENS.pop(identity, None)

        try:
            reference = weakref.ref(obj, remove)
        except TypeError as exc:
            raise TypeError(f"Unsupported cache argument type: {type(obj).__name__}") from exc
        _INSTANCE_TOKENS[identity] = (reference, token)
        return token


def cached(
    ttl: float = 300.0,
    key_prefix: str = "",
    *,
    cache_for: Callable[[Any], TTLCache] | None = None,
    cacheable: Callable[[Any], bool] | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Decorator to cache function results with a time-to-live.

    Args:
        ttl: Time-to-live in seconds.
        key_prefix: Optional prefix for the cache key.
        cache_for: Explicit cache selector for a method owner (first argument).
        cacheable: Decides whether a result may be stored; every result except None by default.

    Returns:
        Decorated function.

    Raises:
        TypeError: If the function is a coroutine or generator, whose result
            object can be consumed only once and so cannot be cached.
    """

    def decorator(func: Callable[_P, _R]) -> Callable[_P, _R]:
        module = getattr(func, "__module__", type(func).__module__)
        qualified_name = getattr(func, "__qualname__", type(func).__qualname__)
        prefix = key_prefix or f"{module}.{qualified_name}"
        if inspect.iscoroutinefunction(func) or inspect.isgeneratorfunction(func) or inspect.isasyncgenfunction(func):
            raise TypeError(f"{qualified_name}: only plain functions can be cached, not coroutines or generators")
        signature = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            arguments = signature.bind(*args, **kwargs)
            arguments.apply_defaults()
            cache_key = f"{prefix}:" + repr(
                [(name, _cache_key_part(value)) for name, value in arguments.arguments.items()]
            )
            owner = arguments.arguments[next(iter(signature.parameters))] if cache_for is not None else None
            cache = cache_for(owner) if cache_for is not None else get_global_cache()
            return cache.get_or_compute(cache_key, lambda: func(*args, **kwargs), ttl=ttl, cacheable=cacheable)

        return cast(Callable[_P, _R], wrapper)

    return decorator
