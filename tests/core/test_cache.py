import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from openmarkets.core.cache import TTLCache, cached, get_global_cache


def test_ttl_cache_basic():
    cache = TTLCache(default_ttl=1.0, maxsize=3)
    cache.set("key1", "val1")
    assert cache.get("key1") == "val1"
    assert cache.get("missing") is None
    assert len(cache) == 1

    cache.clear()
    assert len(cache) == 0
    assert cache.get("key1") is None


def test_ttl_cache_expiration():
    cache = TTLCache(default_ttl=0.1)
    cache.set("temp", "data")
    assert cache.get("temp") == "data"
    time.sleep(0.15)
    assert cache.get("temp") is None


def test_ttl_cache_maxsize_eviction():
    cache = TTLCache(default_ttl=10.0, maxsize=2)
    cache.set("k1", "v1")
    cache.set("k2", "v2")
    cache.set("k3", "v3")  # should evict oldest/expired
    assert cache.get("k3") == "v3"
    assert len(cache) <= 2


def test_cached_decorator():
    call_count = 0

    @cached(ttl=1.0, key_prefix="test_fn")
    def compute(x: int) -> int:
        nonlocal call_count
        call_count += 1
        return x * 2

    assert compute(5) == 10
    assert call_count == 1
    # Cached call
    assert compute(5) == 10
    assert call_count == 1
    # Different arg
    assert compute(6) == 12
    assert call_count == 2


def test_get_global_cache():
    cache = get_global_cache()
    assert isinstance(cache, TTLCache)


def test_equivalent_call_forms_and_mapping_order_share_a_cache_entry():
    calls = []

    @cached()
    def calculate(value, options=None):
        calls.append(value)
        return value

    assert calculate(5) == calculate(value=5, options=None)
    assert calculate(6, {"a": 1, "b": 2}) == calculate(options={"b": 2, "a": 1}, value=6)
    assert calls == [5, 6]


def test_cache_does_not_mutate_owners_or_ignore_infrastructure_by_name():
    class ExampleRepository:
        pass

    calls = []

    @cached()
    def calculate(repository):
        calls.append(repository)
        return len(calls)

    first, second = ExampleRepository(), ExampleRepository()
    assert calculate(first) == 1
    assert calculate(second) == 2
    assert first.__dict__ == second.__dict__ == {}


def test_cache_validates_capacity_and_ttl():
    with pytest.raises(ValueError, match="maxsize"):
        TTLCache(maxsize=0)
    cache = TTLCache()
    with pytest.raises(ValueError, match="ttl"):
        cache.set("x", 1, ttl=0)


def test_cache_does_not_share_mutable_values():
    cache = TTLCache()
    original = {"items": [1]}
    cache.set("x", original)
    original["items"].append(2)
    fetched = cache.get("x")
    fetched["items"].append(3)
    assert cache.get("x") == {"items": [1]}


def test_cached_decorator_coalesces_same_key_concurrent_misses():
    calls = 0

    @cached(ttl=10, key_prefix="single-flight-regression")
    def slow(value: int) -> int:
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return value

    with ThreadPoolExecutor(max_workers=8) as executor:
        assert list(executor.map(slow, [7] * 8)) == [7] * 8
    assert calls == 1


def test_nested_cached_calls_do_not_deadlock_on_lock_stripe_collision(monkeypatch):
    """Nested cached functions can hash to the same fixed lock stripe."""
    import openmarkets.core.cache as cache_module

    get_global_cache().clear()
    monkeypatch.setattr(cache_module, "hash", lambda key: 0, raising=False)

    @cached(ttl=10, key_prefix="nested-cache-inner")
    def inner(value: int) -> int:
        return value * 2

    @cached(ttl=10, key_prefix="nested-cache-outer")
    def outer(value: int) -> int:
        return inner(value) + 1

    result: list[int] = []
    worker = threading.Thread(target=lambda: result.append(outer(4)), daemon=True)
    worker.start()
    worker.join(timeout=1)

    assert not worker.is_alive(), "same-stripe nested cache call deadlocked"
    assert result == [9]


def test_blocked_cache_miss_does_not_block_an_independent_runtime(monkeypatch):
    import openmarkets.core.cache as cache_module
    from openmarkets.core.runtime import ProviderRuntime
    from openmarkets.services.stock import StockService

    # Force the same stripe regardless of the two services' distinct key identities.
    monkeypatch.setattr(cache_module, "hash", lambda key: 0, raising=False)
    entered, release = threading.Event(), threading.Event()

    def slow_fetch(ticker):
        entered.set()
        assert release.wait(timeout=5)
        return {"price": 10}

    slow_repository, fast_repository = Mock(), Mock()
    slow_repository.get_fast_info.side_effect = slow_fetch
    fast_repository.get_fast_info.return_value = {"price": 20}
    first, second = ProviderRuntime(), ProviderRuntime()
    try:
        slow = StockService(repository=slow_repository, runtime=first)
        fast = StockService(repository=fast_repository, runtime=second)
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = executor.submit(slow.get_fast_info, "AAPL")
            try:
                assert entered.wait(timeout=2)
                independent = executor.submit(fast.get_fast_info, "AAPL")
                assert independent.result(timeout=2) == {"price": 20}
                assert not pending.done()
                assert len(first.cache) == 0
                assert len(second.cache) == 1
            finally:
                release.set()
            assert pending.result(timeout=2) == {"price": 10}
        assert slow.get_fast_info("AAPL") == {"price": 10}
        assert fast.get_fast_info("AAPL") == {"price": 20}
        slow_repository.get_fast_info.assert_called_once()
        fast_repository.get_fast_info.assert_called_once()
    finally:
        release.set()
        first.close()
        second.close()


def test_failed_computation_releases_coordination_and_is_not_cached():
    cache = TTLCache()
    compute = Mock(side_effect=[ValueError("failed"), {"values": [1]}])
    with pytest.raises(ValueError, match="failed"):
        cache.get_or_compute("key", compute)
    assert len(cache) == 0
    assert cache.get_or_compute("key", compute) == {"values": [1]}
    fetched = cache.get_or_compute("key", compute)
    fetched["values"].append(2)
    assert cache.get_or_compute("key", compute) == {"values": [1]}
    assert compute.call_count == 2


def test_none_results_remain_uncached():
    cache = TTLCache()
    compute = Mock(return_value=None)
    assert cache.get_or_compute("key", compute) is None
    assert cache.get_or_compute("key", compute) is None
    assert compute.call_count == 2
    assert len(cache) == 0
