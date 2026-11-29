"""Validation helpers at external provider boundaries."""

import threading
from collections.abc import Mapping
from functools import wraps
from json import JSONDecodeError
from typing import TYPE_CHECKING, Any, Callable, ParamSpec, TypeVar

from curl_cffi.requests import Session
from curl_cffi.requests.exceptions import RequestException
from pydantic import BaseModel, ValidationError

from openmarkets.core.exceptions import (
    APIError,
    DataUnavailableError,
    OpenMarketsException,
    ProviderContractError,
    ProviderUnavailableError,
)
from openmarkets.core.http import get_session
from openmarkets.core.runtime import ProviderRuntime

_P = ParamSpec("_P")
_R = TypeVar("_R")
_Model = TypeVar("_Model", bound=BaseModel)
_YAHOO_OPERATION_LOCK = threading.RLock()

if TYPE_CHECKING:
    import pandas as pd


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


def provider_operation(operation: Callable[_P, _R]) -> Callable[_P, _R]:
    """Translate transport failures without masking errors in repository logic.

    Domain errors retain their classification; user-argument ValueError remains
    visible. Unexpected programming exceptions are not converted to empty data.
    """

    @wraps(operation)
    def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        try:
            return operation(*args, **kwargs)
        except OpenMarketsException:
            raise
        except JSONDecodeError as exc:
            raise ProviderContractError(f"{operation.__qualname__}: malformed upstream JSON") from exc
        except RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                raise DataUnavailableError(f"{operation.__qualname__}: upstream HTTP {status}") from exc
            if isinstance(status, int) and 400 <= status < 500 and status not in (408, 429):
                raise APIError(f"{operation.__qualname__}: upstream HTTP {status}") from exc
            raise ProviderUnavailableError(f"{operation.__qualname__}: upstream request failed: {exc}") from exc
        except (ConnectionError, TimeoutError) as exc:
            raise ProviderUnavailableError(f"{operation.__qualname__}: upstream request failed: {exc}") from exc

    return wrapped


class ProviderAdapter:
    """Own transport dependencies outside domain operation signatures.

    Injected transports belong to their caller. Server-created adapters receive
    a runtime at construction and resolve its lazy session only during I/O.
    Direct Python adapters use the documented process-wide fallback session.
    """

    def __init__(self, session: Session | None = None, *, runtime: ProviderRuntime | None = None):
        self._session = session
        self._runtime = runtime

    @property
    def session(self) -> Session:
        if self._session is not None:
            return self._session
        return self._runtime.session if self._runtime is not None else get_session()


_Adapter = TypeVar("_Adapter")


def validate_provider_resources(
    adapter: _Adapter, *, runtime: ProviderRuntime | None = None, session: Session | None = None
) -> _Adapter:
    """Reject conflicting resources without mutating an injected dependency.

    Provider adapters must be constructed with their resources. Duck-typed
    repositories own their implementation and need no transport interface.
    """
    if isinstance(adapter, ProviderAdapter):
        if runtime is not None and adapter._runtime is not runtime:
            raise ValueError(
                "Construct the provider adapter with the service runtime; independent runtimes cannot be mixed"
            )
        if session is not None and adapter._session is not session:
            matches_runtime = (
                adapter._session is None and adapter._runtime is not None and adapter._runtime.uses_session(session)
            )
            if not matches_runtime:
                raise ValueError(
                    "Construct the provider adapter with the service session; injected sessions cannot be replaced"
                )
    return adapter


def dataframe_records(value: Any, source: str, *, transpose: bool = False) -> list[dict[str, Any]]:
    """Convert an optional provider DataFrame to records without mutating it."""
    if value is None:
        return []
    value = require_dataframe(value, source)
    if value.empty:
        return []
    frame = value.transpose() if transpose else value
    return frame.reset_index().to_dict(orient="records")


def require_dataframe(value: Any, source: str, *, columns: tuple[str, ...] = ()) -> "pd.DataFrame":
    """Check provider frame shape before downstream indexing or calculations.

    Empty frames represent absence; required columns apply to nonempty results.
    This deliberately does not translate exceptions from subsequent computation.
    """
    import pandas as pd

    if not isinstance(value, pd.DataFrame):
        raise ProviderContractError(f"{source} returned {type(value).__name__}; expected a pandas DataFrame")
    if not value.empty and (missing := [column for column in columns if column not in value.columns]):
        raise ProviderContractError(f"{source} is missing required columns: {', '.join(missing)}")
    return value


def require_mapping(value: Any, source: str) -> Mapping[str, Any]:
    """Require a non-empty mapping for singleton provider responses."""
    if value is None or (isinstance(value, Mapping) and not value):
        raise DataUnavailableError(f"No data available from {source}.")
    if not isinstance(value, Mapping):
        raise ProviderContractError(f"{source} returned {type(value).__name__}; expected a mapping")
    return value


def provider_model(model: type[_Model], value: Any, source: str) -> _Model:
    """Validate a singleton without allowing unknown fields to fabricate all-null data."""
    mapping = require_mapping(value, source)
    result = decode_model(model, mapping, source)
    # Pydantic owns alias choices, paths, and name-population policy.
    if not result.model_fields_set.intersection(model.model_fields):
        raise ProviderContractError(f"{source} contains none of the expected {model.__name__} fields")
    return result


def decode_model(model: type[_Model], value: Any, source: str) -> _Model:
    """Validate provider data at the point it enters a typed domain contract.

    Expand provider dict-like objects (notably Yahoo FastInfo) before validation.
    Shape errors are translated only within that expansion and schema validation.
    Programming errors in validators or calculations keep their original type.
    """
    if not isinstance(value, Mapping) and callable(getattr(value, "keys", None)):
        try:
            value = dict(value)
        except (KeyError, IndexError, AttributeError, TypeError) as exc:
            raise ProviderContractError(f"{source}: malformed upstream mapping: {exc}") from exc
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        raise ProviderContractError(f"{source}: malformed upstream data: {exc}") from exc
