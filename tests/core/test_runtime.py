"""Server resource isolation, lifecycle, and bounded aggregate execution."""

import inspect
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mcp import Client

from openmarkets.core.concurrency import ExecutionPool
from openmarkets.core.config import Settings
from openmarkets.core.mcpserver import create_mcp
from openmarkets.core.profiles import MODULES
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.services.stock import StockService


def test_runtime_sessions_are_lazy_and_independent(monkeypatch):
    factory = Mock(side_effect=lambda **kw: Mock(**kw))
    monkeypatch.setattr("curl_cffi.requests.Session", factory)
    first, second = ProviderRuntime(2), ProviderRuntime(9)
    try:
        factory.assert_not_called()
        session = first.session
        assert session is not second.session
        assert factory.call_args.kwargs["timeout"] == 9
        first.close()
        session.close.assert_called_once()
        second.session.close.assert_not_called()
        with pytest.raises(RuntimeError, match="closed"):
            _ = first.session
    finally:
        first.close()
        second.close()


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), 0, -1])
def test_time_limits_are_finite_and_positive(timeout):
    with pytest.raises(ValueError):
        ProviderRuntime(timeout)
    with pytest.raises(ValueError):
        ExecutionPool(timeout=timeout)
    with pytest.raises(ValueError):
        Settings(timeout=timeout)


def test_injected_transport_remains_owned_by_caller():
    session = Mock()
    runtime = ProviderRuntime(session=session)
    assert runtime.session is session
    runtime.close()
    session.close.assert_not_called()


def test_replacing_a_service_preserves_other_services_cached_results():
    first, second = ProviderRuntime(), ProviderRuntime()
    repository = Mock()
    repository.get_fast_info.return_value = {"price": 10}
    adapter = StockService(repository=repository, runtime=first)
    unrelated_repository = Mock()
    unrelated_repository.get_fast_info.return_value = {"price": 99}
    unrelated = StockService(repository=unrelated_repository, runtime=first)
    try:
        assert adapter.get_fast_info("AAPL") == {"price": 10}
        assert unrelated.get_fast_info("MSFT") == {"price": 99}
        assert len(first.cache) == 2
        assert len(second.cache) == 0
        replacement = Mock()
        replacement.get_fast_info.return_value = {"price": 20}
        with pytest.raises(AttributeError):
            adapter.repository = replacement
        new_adapter = StockService(repository=replacement, runtime=first)
        assert new_adapter.get_fast_info(ticker="AAPL") == {"price": 20}
        assert adapter.get_fast_info(ticker="AAPL") == {"price": 10}
        assert unrelated.get_fast_info("MSFT") == {"price": 99}
        repository.get_fast_info.assert_called_once()
        unrelated_repository.get_fast_info.assert_called_once()
        assert len(first.cache) == 3
    finally:
        first.close()
        second.close()


@pytest.mark.asyncio
async def test_server_lifespan_closes_only_its_own_runtime():
    first = create_mcp(Settings(profile="minimal", timeout=2))
    second = create_mcp(Settings(profile="minimal", timeout=9))
    try:
        assert first.provider_runtime is not second.provider_runtime
        async with Client(first):
            assert first.provider_runtime.timeout == 2
        with pytest.raises(RuntimeError, match="closed"):
            _ = first.provider_runtime.session
        assert second.provider_runtime.session is not None
    finally:
        first.close()
        second.close()


def test_pool_deadline_and_saturation_do_not_wait_indefinitely():
    release, started = threading.Event(), threading.Event()
    pool = ExecutionPool(workers=1, capacity=1, timeout=0.02)

    def blocking():
        started.set()
        release.wait(timeout=2)

    try:
        with pytest.raises(TimeoutError, match="deadline"):
            pool.gather({"blocked": blocking})
        assert started.is_set()
        with pytest.raises(TimeoutError, match="capacity"):
            pool.gather({"second": lambda: 1})
    finally:
        release.set()
        pool.close()


def test_repository_operations_do_not_expose_transport_parameters():
    import importlib
    from pathlib import Path

    from openmarkets.core.provider import ProviderAdapter

    for path in (Path(__file__).parents[2] / "src/openmarkets/repositories").glob("*.py"):
        module = importlib.import_module(f"openmarkets.repositories.{path.stem}")
        for _, candidate in inspect.getmembers(module, inspect.isclass):
            if candidate.__module__ != module.__name__:
                continue
            for name, operation in inspect.getmembers(candidate, inspect.isfunction):
                if not name.startswith("_"):
                    assert "session" not in inspect.signature(operation).parameters, (candidate.__name__, name)
            if issubclass(candidate, ProviderAdapter):
                assert "session" in inspect.signature(candidate).parameters


def test_every_registry_type_binds_its_concrete_adapters_to_the_runtime():
    from openmarkets.core.profiles import MODULES, PROFILE_NAMES, PROFILE_SERVICE_NAMES, load_service
    from openmarkets.core.provider import ProviderAdapter

    session = Mock()
    runtime = ProviderRuntime(session=session)
    try:
        assert set(PROFILE_SERVICE_NAMES) == PROFILE_NAMES
        for adapter_type in (load_service(name) for name in MODULES):
            assert inspect.isclass(adapter_type)
            service = adapter_type(runtime=runtime)
            for name in (
                "repository",
                "wsj_repository",
                "history_repository",
                "indicators_repository",
                "fertilizer_repository",
            ):
                adapter = getattr(service, name, None)
                if adapter is not None:
                    assert isinstance(adapter, ProviderAdapter)
                    assert adapter.session is session
    finally:
        runtime.close()


def test_runtime_shutdown_does_not_hold_the_session_lock_while_draining():
    runtime = ProviderRuntime()
    started, release = threading.Event(), threading.Event()

    def operation():
        started.set()
        release.wait(timeout=2)
        try:
            _ = runtime.session
        except RuntimeError:
            pass  # Shutdown rejects late work; the worker must still drain.

    caller = threading.Thread(target=lambda: runtime.execution.gather({"operation": operation}), daemon=True)
    closer = threading.Thread(target=runtime.close, daemon=True)
    caller.start()
    assert started.wait(timeout=1)
    closer.start()
    release.set()
    caller.join(timeout=2)
    closer.join(timeout=2)
    assert not caller.is_alive() and not closer.is_alive()


def test_yahoo_lazy_fetch_cannot_switch_another_adapters_session(monkeypatch):
    from openmarkets.repositories.stock import YFinanceStockRepository

    first_started, second_attempted, release_first = threading.Event(), threading.Event(), threading.Event()
    second_constructed = threading.Event()
    shared = {}

    class Ticker:
        def __init__(self, ticker, session):
            self.ticker = ticker
            shared["session"] = session
            if ticker == "SECOND":
                second_constructed.set()

        @property
        def info(self):
            if self.ticker == "FIRST":
                first_started.set()
                release_first.wait(timeout=2)
            return {"symbol": self.ticker, "currency": shared["session"].currency}

    monkeypatch.setattr("yfinance.Ticker", Ticker)
    first = YFinanceStockRepository(session=SimpleNamespace(currency="USD"))
    second = YFinanceStockRepository(session=SimpleNamespace(currency="EUR"))

    def second_call():
        second_attempted.set()
        return second.get_info("SECOND")

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_result = executor.submit(first.get_info, "FIRST")
        assert first_started.wait(timeout=1)
        second_result = executor.submit(second_call)
        assert second_attempted.wait(timeout=1)
        assert not second_constructed.wait(timeout=0.05)
        release_first.set()
        assert first_result.result(timeout=2).currency == "USD"
        assert second_result.result(timeout=2).currency == "EUR"


def test_provider_dependency_cannot_be_rebound_to_another_servers_runtime():
    from openmarkets.repositories.stock import YFinanceStockRepository

    first, second = ProviderRuntime(), ProviderRuntime()
    repository = YFinanceStockRepository(runtime=first)
    try:
        original = StockService(repository=repository, runtime=first)
        with pytest.raises(ValueError, match="independent runtimes"):
            StockService(repository=repository, runtime=second)
        assert original.repository._runtime is first
    finally:
        first.close()
        second.close()


def test_falsey_injected_repository_is_used_without_requiring_a_resource_interface():
    class Repository:
        def __bool__(self):
            return False

        def get_fast_info(self, ticker):
            return {"symbol": ticker}

    repository = Repository()
    service = StockService(repository=repository)
    assert service.repository is repository
    assert service.get_fast_info("AAPL") == {"symbol": "AAPL"}


def test_shared_repository_transport_and_cached_results_survive_conflicting_injection():
    from openmarkets.core.provider import ProviderAdapter

    class Repository(ProviderAdapter):
        def get_fast_info(self, ticker):
            return self.session.get(ticker)

    original_session, replacement_session = Mock(), Mock()
    original_session.get.return_value = {"price": 10}
    repository = Repository(session=original_session)
    original = StockService(repository=repository)
    assert original.get_fast_info("AAPL") == {"price": 10}
    with pytest.raises(ValueError, match="sessions cannot be replaced"):
        StockService(repository=repository, session=replacement_session)
    shared = StockService(repository=repository, session=original_session)
    assert original.repository.session is original_session
    assert shared.repository is repository
    assert original.get_fast_info("MSFT") == {"price": 10}
    assert original.get_fast_info("AAPL") == {"price": 10}
    assert original_session.get.call_count == 2
    replacement_session.get.assert_not_called()


def test_unconfigured_injected_provider_is_not_bound_implicitly():
    from openmarkets.repositories.stock import YFinanceStockRepository

    repository = YFinanceStockRepository()
    runtime = ProviderRuntime()
    try:
        with pytest.raises(ValueError, match="Construct the provider adapter"):
            StockService(repository=repository, runtime=runtime)
        assert repository._runtime is None
    finally:
        runtime.close()


@pytest.mark.parametrize("borrowed", [True, False])
def test_injected_repository_accepts_its_existing_runtime_session_without_rebinding(monkeypatch, borrowed):
    from openmarkets.repositories.stock import YFinanceStockRepository

    session = Mock()
    factory = Mock(return_value=session)
    monkeypatch.setattr("curl_cffi.requests.Session", factory)
    runtime = ProviderRuntime(session=session if borrowed else None)
    try:
        assert runtime.session is session
        factory.reset_mock()
        repository = YFinanceStockRepository(runtime=runtime)
        service = StockService(repository=repository, runtime=runtime, session=session)
        assert service.repository is repository
        assert service.repository.session is session
        assert repository._session is None
        factory.assert_not_called()
    finally:
        runtime.close()
    assert session.close.call_count == (0 if borrowed else 1)


def test_conflicting_session_validation_does_not_create_a_lazy_runtime_session(monkeypatch):
    from openmarkets.repositories.stock import YFinanceStockRepository

    factory = Mock()
    monkeypatch.setattr("curl_cffi.requests.Session", factory)
    runtime = ProviderRuntime()
    try:
        repository = YFinanceStockRepository(runtime=runtime)
        with pytest.raises(ValueError, match="sessions cannot be replaced"):
            StockService(repository=repository, runtime=runtime, session=Mock())
        factory.assert_not_called()
        assert repository._session is None
    finally:
        runtime.close()


def test_explicit_adapter_session_takes_precedence_over_its_runtime_session():
    from openmarkets.repositories.stock import YFinanceStockRepository

    runtime_session, override = Mock(), Mock()
    runtime = ProviderRuntime(session=runtime_session)
    try:
        repository = YFinanceStockRepository(runtime=runtime, session=override)
        with pytest.raises(ValueError, match="sessions cannot be replaced"):
            StockService(repository=repository, runtime=runtime, session=runtime_session)
        assert repository.session is override
    finally:
        runtime.close()


@pytest.mark.parametrize("module_name", list(MODULES))
def test_service_dependencies_are_read_only_and_resources_exist_before_publication(module_name):
    from openmarkets.core.profiles import load_service

    runtime = ProviderRuntime(session=Mock())
    try:
        service = load_service(module_name)(runtime=runtime)
        assert service.session is runtime.session
        assert service.result_cache is runtime.cache
        with pytest.raises(AttributeError):
            service.repository = Mock()
        if hasattr(service, "wsj_repository"):
            with pytest.raises(AttributeError):
                service.wsj_repository = Mock()
    finally:
        runtime.close()


def test_enabled_sources_are_fixed_for_the_lifetime_of_schemas_and_cached_results():
    enabled = {"wsj"}
    runtime = ProviderRuntime(providers=enabled)
    try:
        enabled.add("yahoo")
        assert runtime.providers == frozenset({"wsj"})
        with pytest.raises(AttributeError):
            runtime.providers = frozenset({"yahoo"})
    finally:
        runtime.close()
