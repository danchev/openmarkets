"""Serialize Yahoo operations and translate yfinance failures."""

import threading
from functools import wraps
from typing import Callable, ParamSpec, TypeVar

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError, ProviderUnavailableError
from openmarkets.core.provider import ProviderAdapter, provider_operation

_P = ParamSpec("_P")
_R = TypeVar("_R")
_YAHOO_OPERATION_LOCK = threading.RLock()


def yahoo_operation(operation: Callable[_P, _R]) -> Callable[_P, _R]:
    """Keep Yahoo's process-global session from changing during an operation.

    yfinance's YfData singleton replaces its session whenever a Ticker/Market is
    created. Protect the complete lazy fetch, not just object construction.
    Nested repository calls use the same reentrant gate. This intentionally
    serializes Yahoo operations; independent WSJ/SEC/FRED work remains parallel.
    """
    boundary = provider_operation(operation)

    @wraps(operation)
    def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        from yfinance.exceptions import YFDataException, YFInvalidPeriodError, YFRateLimitError, YFTickerMissingError

        owner = args[0] if args else None
        runtime = owner._runtime if isinstance(owner, ProviderAdapter) else None
        timeout = runtime.execution.timeout if runtime is not None else 30.0
        if not _YAHOO_OPERATION_LOCK.acquire(timeout=timeout):
            raise ProviderUnavailableError("Yahoo provider capacity is busy; retry later")
        try:
            return boundary(*args, **kwargs)
        except YFTickerMissingError as exc:
            raise DataUnavailableError(f"{operation.__qualname__}: {exc.rationale}") from exc
        except YFInvalidPeriodError as exc:
            raise ValueError(str(exc)) from exc
        except YFDataException as exc:
            raise ProviderContractError(f"{operation.__qualname__}: malformed Yahoo response: {exc}") from exc
        except YFRateLimitError as exc:
            raise ProviderUnavailableError(f"{operation.__qualname__}: upstream request failed: {exc}") from exc
        finally:
            _YAHOO_OPERATION_LOCK.release()

    return wrapped
