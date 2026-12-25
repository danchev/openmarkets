"""Import paths from before providers became plugins keep working, with a deprecation warning."""

import ast
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

from openmarkets.core import ports

SOURCE = Path(__file__).parents[1] / "src"
YAHOO = ("analysis", "crypto", "financials", "funds", "holdings", "options", "portfolio", "screener")
MOVED_MODULES = {
    "openmarkets.core.fred": "openmarkets.providers.fred.client",
    "openmarkets.core.sec": "openmarkets.providers.sec.client",
    "openmarkets.core.wsj": "openmarkets.providers.wsj.client",
    "openmarkets.repositories.greenmarkets": "openmarkets.providers.greenmarkets.repository",
    "openmarkets.repositories.macroeconomics": "openmarkets.providers.fred.repository",
    "openmarkets.repositories.sec": "openmarkets.providers.sec.repository",
    "openmarkets.services.macroeconomics": "openmarkets.providers.fred.service",
    "openmarkets.services.sec": "openmarkets.providers.sec.service",
    "openmarkets.services.markets": "openmarkets.providers.yahoo.services.markets",
    **{
        f"openmarkets.{layer}.{name}": f"openmarkets.providers.yahoo.{layer}.{name}"
        for layer in ("repositories", "services")
        for name in (*YAHOO, "sector_industry", "stock")
    },
    **{
        f"openmarkets.{layer}.{name}": f"openmarkets.providers.wsj.{layer}.{name}"
        for layer in ("repositories", "services")
        for name in ("commodities", "fixed_income", "forex")
    },
}
MOVED_ATTRIBUTES = {
    (
        "openmarkets.repositories.markets",
        "YFinanceMarketsRepository",
    ): "openmarkets.providers.yahoo.repositories.markets",
    ("openmarkets.repositories.markets", "WSJMarketsRepository"): "openmarkets.providers.wsj.repositories.markets",
    ("openmarkets.repositories.history", "YahooHistoryRepository"): "openmarkets.providers.yahoo.repositories.history",
    ("openmarkets.repositories.history", "yahoo_history_records"): "openmarkets.providers.yahoo.repositories.history",
    ("openmarkets.repositories.history", "WSJHistoryRepository"): "openmarkets.providers.wsj.repositories.history",
    ("openmarkets.repositories.history", "WSJ_PERIODS"): "openmarkets.providers.wsj.repositories.history",
    ("openmarkets.repositories.history", "WSJ_INTERVALS"): "openmarkets.providers.wsj.repositories.history",
    ("openmarkets.core.provider", "yahoo_operation"): "openmarkets.providers.yahoo.operation",
    ("openmarkets.core.provider", "_YAHOO_OPERATION_LOCK"): "openmarkets.providers.yahoo.operation",
}


def test_every_module_path_of_the_previous_release_is_covered():
    """36 paths left the package: 35 modules moved whole and one was divided between two providers."""
    assert len(MOVED_MODULES) == 35
    assert "openmarkets.repositories.markets" in {module for module, _ in MOVED_ATTRIBUTES}


@pytest.mark.parametrize(("old", "new"), sorted(MOVED_MODULES.items()))
def test_a_moved_module_is_the_same_module_at_its_old_path(old, new):
    sys.modules.pop(old, None)
    with pytest.warns(DeprecationWarning, match=f"{old} is deprecated .* import {new} instead") as caught:
        __import__(old)
    legacy = sys.modules[old]
    assert legacy is import_module(new) is import_module(old)
    # The warning points at the importing code, not at the compatibility layer.
    assert caught[0].filename == __file__
    parent, _, child = old.rpartition(".")
    assert getattr(import_module(parent), child) is legacy


@pytest.mark.parametrize(("location", "new"), sorted(MOVED_ATTRIBUTES.items()))
def test_a_moved_name_resolves_from_its_old_module(location, new):
    module, name = location
    with pytest.warns(DeprecationWarning, match=f"{module}.{name} is deprecated .* import {new}.{name} instead"):
        legacy = getattr(import_module(module), name)
    assert legacy is getattr(import_module(new), name)
    with pytest.raises(AttributeError, match="has no attribute 'missing'"):
        import_module(module).missing  # noqa: B018


def type_checking_imports(module):
    """Names a type checker sees at a path: the imports guarded by TYPE_CHECKING, by source module."""
    tree = ast.parse(Path(import_module(module).__file__ or "").read_text(encoding="utf-8"))
    guarded = [node for node in tree.body if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING"]
    return {
        (statement.module, alias.asname or alias.name)
        for node in guarded
        for statement in node.body
        if isinstance(statement, ast.ImportFrom)
        for alias in statement.names
    }


@pytest.mark.parametrize(("old", "new"), sorted(MOVED_MODULES.items()))
def test_a_moved_module_keeps_its_static_types_at_the_old_path(old, new):
    """The runtime alias is invisible to type checkers, so each stub re-exports its target for them."""
    source = (SOURCE / (old.replace(".", "/") + ".py")).read_text(encoding="utf-8")
    guarded = [node for node in ast.parse(source).body if isinstance(node, ast.If)]
    assert [ast.unparse(node) for node in guarded] == [f"if TYPE_CHECKING:\n    from {new} import *"]


@pytest.mark.parametrize(("location", "new"), sorted(MOVED_ATTRIBUTES.items()))
def test_a_moved_public_name_keeps_its_static_type_at_the_old_path(location, new):
    module, name = location
    if not name.startswith("_"):
        assert (new, name) in type_checking_imports(module)


def test_old_style_imports_work_in_a_fresh_interpreter_and_stay_lazy():
    script = """
import sys, warnings
warnings.simplefilter("error", DeprecationWarning)
import openmarkets.repositories.history, openmarkets.repositories.markets, openmarkets.core.provider
assert "yfinance" not in sys.modules
warnings.simplefilter("ignore", DeprecationWarning)
from openmarkets.repositories.markets import WSJMarketsRepository
from openmarkets.services.fixed_income import FixedIncomeService
assert "yfinance" not in sys.modules
from openmarkets.services.stock import StockService
from openmarkets.repositories.stock import YFinanceStockRepository
from openmarkets.core.wsj import fetch_wsj_timeseries
from openmarkets.services import StockService as Current
assert StockService is Current
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "target",
    [
        "openmarkets.providers.yahoo.services.markets:MarketsService",
        "openmarkets.services.history:PriceHistoryService",
        "openmarkets.services.indices:MarketIndexService",
        "openmarkets.providers.greenmarkets.service:FertilizerService",
    ],
)
def test_constructors_whose_dependencies_changed_take_resources_by_keyword_only(target):
    """A second positional argument used to be another repository; it must not become the session."""
    module, _, name = target.partition(":")
    service = getattr(import_module(module), name)
    with pytest.raises(TypeError, match="positional argument"):
        service(None, object())
    assert service(None, session=None, runtime=None)


def test_services_package_names_agree_at_run_time_and_for_type_checkers():
    """The lazy map, ``__all__``, and the static imports are three spellings of one list."""
    from pathlib import Path

    import openmarkets.services as services

    assert services.__all__ == sorted(services._SERVICES)
    source = Path(services.__file__).read_text(encoding="utf-8")
    for name, module in services._SERVICES.items():
        assert f"    from {module} import {name} as {name}\n" in source
        assert getattr(services, name).__module__ == module


def test_the_benchmark_rows_of_the_previous_release_keep_their_shape():
    name = "openmarkets.providers.yahoo.repositories.markets.YAHOO_BENCHMARKS"
    with pytest.warns(DeprecationWarning, match=f"markets.BENCHMARKS is deprecated .* import {name} instead") as caught:
        from openmarkets.repositories.markets import BENCHMARKS
    assert caught[0].filename == __file__
    assert BENCHMARKS[0] == ("SP500", "^GSPC", "S&P 500 Index", "US")
    assert BENCHMARKS[-1] == ("VIX", "^VIX", "CBOE Volatility Index (VIX)", "US")
    assert [(alias, label, region) for alias, _, label, region in BENCHMARKS] == list(ports.BENCHMARKS)


@pytest.mark.parametrize("module", sorted({module for module, _ in MOVED_ATTRIBUTES}))
def test_a_star_import_still_provides_the_public_names_that_moved(module):
    names: dict[str, object] = {}
    with pytest.warns(DeprecationWarning):
        exec(f"from {module} import *", names)  # noqa: S102
    moved = {name for location, name in MOVED_ATTRIBUTES if location == module and not name.startswith("_")}
    assert moved and moved <= names.keys()


@pytest.mark.parametrize("module", sorted({module for module, _ in MOVED_ATTRIBUTES}))
def test_type_checkers_are_not_told_that_every_name_exists(module):
    """A module-level ``__getattr__`` makes any name valid, so it must be hidden from them."""
    tree = ast.parse(Path(import_module(module).__file__ or "").read_text(encoding="utf-8"))
    assert "__getattr__ =" not in "\n".join(ast.unparse(node) for node in tree.body if not isinstance(node, ast.If))
    guarded = [node for node in tree.body if isinstance(node, ast.If) and "__getattr__ =" in ast.unparse(node)]
    assert [ast.unparse(node.test) for node in guarded] == ["not TYPE_CHECKING"]
