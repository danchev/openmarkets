"""Tests for the concurrent fan-out helper."""

import threading
import time

import pytest

from openmarkets.core.concurrency import gather


def test_gather_returns_results_keyed_by_name():
    assert gather({"a": lambda: 1, "b": lambda: 2}) == {"a": 1, "b": 2}


def test_gather_handles_empty_input():
    assert gather({}) == {}


def test_gather_runs_calls_concurrently():
    """Latency must be the slowest call, not the sum of all calls."""
    calls = {str(index): (lambda: time.sleep(0.1)) for index in range(5)}

    started = time.perf_counter()
    gather(calls)
    elapsed = time.perf_counter() - started

    # Sequential would take ~0.5s; allow generous headroom for slow CI.
    assert elapsed < 0.35


def test_gather_propagates_the_first_exception():
    """A failing sub-request must surface, not be silently omitted."""

    def boom():
        raise ValueError("upstream failed")

    with pytest.raises(ValueError, match="upstream failed"):
        gather({"ok": lambda: 1, "bad": boom})


def test_cancelled_queued_work_releases_the_actual_pool_capacity():
    """After cancellation, a new task can queue behind an occupied worker."""
    from openmarkets.core.concurrency import ExecutionPool

    pool = ExecutionPool(workers=1, capacity=2, timeout=0.03)
    running, release, queued_ran = threading.Event(), threading.Event(), threading.Event()

    def blocking():
        running.set()
        release.wait(timeout=5)

    try:
        with pytest.raises(TimeoutError, match="deadline"):
            pool.gather({"running": blocking, "queued": queued_ran.set})
        assert running.is_set()
        assert not queued_ran.is_set()
        # A leaked cancellation slot would reject this immediately as capacity
        # exhaustion. Instead it queues, reaches its deadline, and is cancelled.
        with pytest.raises(TimeoutError, match="deadline"):
            pool.gather({"retry": queued_ran.set})
        assert not queued_ran.is_set()
    finally:
        release.set()
        pool.close()


def test_get_and_shutdown_executor():
    from openmarkets.core.concurrency import get_executor, shutdown_executor

    executor1 = get_executor()
    executor2 = get_executor()
    assert executor1 is executor2

    shutdown_executor()
    # Calling shutdown again is safe
    shutdown_executor()
