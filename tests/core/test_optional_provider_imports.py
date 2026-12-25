"""Keep independent provider adapters usable with their own dependency extras."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    ("blocked", "script"),
    [
        (
            ["curl_cffi", "pandas", "numpy", "yfinance"],
            "from openmarkets.core.runtime import ProviderRuntime\nProviderRuntime().close()",
        ),
        (
            ["pandas", "numpy", "yfinance"],
            """
from openmarkets.providers.wsj.repositories.history import WSJHistoryRepository
from openmarkets.providers.wsj.repositories.markets import WSJMarketsRepository
from openmarkets.repositories.indicators import TechnicalIndicatorRepository
from openmarkets.providers.sec.repository import SECEDGARRepository
from openmarkets.providers.fred.repository import FREDMacroeconomicsRepository
for adapter in (
    WSJHistoryRepository, WSJMarketsRepository, TechnicalIndicatorRepository,
    SECEDGARRepository, FREDMacroeconomicsRepository,
):
    adapter()
from openmarkets.core.http import close_session
close_session()
""",
        ),
    ],
)
def test_optional_provider_imports_are_not_required(blocked, script):
    # A fresh interpreter is essential: the rest of the test suite imports
    # Yahoo/pandas and would otherwise hide accidental eager imports.
    guard = f"""
import importlib.abc
import sys
class RejectOptionalImport(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.partition('.')[0] in {blocked!r}:
            raise AssertionError('Unexpected optional import: ' + fullname)
sys.meta_path.insert(0, RejectOptionalImport())
"""
    result = subprocess.run([sys.executable, "-c", guard + script], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_yahoo_rate_limit_remains_a_temporary_provider_failure():
    from yfinance.exceptions import YFRateLimitError

    from openmarkets.core.exceptions import ProviderUnavailableError
    from openmarkets.providers.yahoo.operation import yahoo_operation

    @yahoo_operation
    def rate_limited():
        raise YFRateLimitError()

    with pytest.raises(ProviderUnavailableError) as failure:
        rate_limited()
    assert isinstance(failure.value.__cause__, YFRateLimitError)
