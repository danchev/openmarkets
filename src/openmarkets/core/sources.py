"""The one place that selects, opens, and checks sources for routed tools.

Routed services and repositories, MCP dispatch, and direct Python calls all
choose a source here, so they agree on preference order, enabled providers,
and installed dependencies. Results are checked here before a caller may cache
them: a source cannot attribute observations to another provider, answer for a
different instrument or sampling interval, or report an empty history as data.
"""

import math
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from inspect import (
    Parameter,
    Signature,
    isasyncgenfunction,
    iscoroutinefunction,
    isfunction,
    isgeneratorfunction,
    signature,
)
from statistics import median
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ValidationError

from openmarkets.core.catalog import resolve_catalog
from openmarkets.core.dependencies import require_providers
from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.ports import BENCHMARKS, MarketIndexSource, PriceHistorySource
from openmarkets.core.provider import ProviderAdapter, validate_provider_resources
from openmarkets.core.registry import BUILTIN_PROVIDERS, MARKET_INDICES_PORT, PRICE_HISTORY_PORT, get_registry
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.schemas.common import iso_calendar_date
from openmarkets.schemas.history import PriceHistory
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot

if TYPE_CHECKING:
    from curl_cffi.requests import Session

# The protocol each port's source must satisfy: its operations and their signatures.
PORT_PROTOCOLS: dict[str, type] = {
    PRICE_HISTORY_PORT: PriceHistorySource,
    MARKET_INDICES_PORT: MarketIndexSource,
}

_Result = TypeVar("_Result", bound=BaseModel)

_BENCHMARKS = {alias: (name, region) for alias, name, region in BENCHMARKS}

# Nominal spacing of consecutive observations for each sampling interval.
# "5d" is absent: providers align five-session bars differently, so its spacing is not checked.
_INTERVAL_SPACING = {
    "1m": timedelta(minutes=1),
    "2m": timedelta(minutes=2),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "60m": timedelta(hours=1),
    "90m": timedelta(minutes=90),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "1wk": timedelta(days=7),
    "1mo": timedelta(days=30),
    "3mo": timedelta(days=91),
}
# Skipped bars are legitimate (sessions, holidays, thin trading), so wide or
# irregular gaps prove nothing. Two patterns do show that another interval was
# sampled: most bars are well inside the requested interval, or the series is
# regular at a coarser supported one. Regular means most gaps are exactly that
# wide and few are narrower: a holiday moves a weekly bar by a day, and an
# hourly session may open with a half-hour bar. This is a safeguard, not proof:
# it accepts what it cannot tell apart from thin trading.
# Calendar intervals and daylight saving need the tolerance.
_MIN_TYPICAL_SPACING = 0.7
_SPACING_TOLERANCE = 0.1
_MIN_REGULAR_SHARE = 2 / 3
_MAX_NARROWER_SHARE = 1 / 5
_MIN_GAPS_FOR_SPACING_CHECK = 4
# A quote may carry the exchange's local date, up to a day ahead of the UTC snapshot.
_MAX_QUOTE_LEAD = timedelta(days=1)


def select_source(port: str, requested: str | None, runtime: ProviderRuntime | None, *, subject: str) -> str:
    """Choose one source for a request from the caller's resolved catalog.

    A server's runtime carries its catalog. A direct Python caller without a
    runtime gets the default catalog of this installation, resolved the same
    way, so both make the same choice. Inside a server, a component must
    therefore hold the server's runtime: the server refuses to start with a
    service or source that did not keep the one it was constructed with.
    """
    catalog = runtime.catalog if runtime is not None else resolve_catalog(allow_empty=True)
    return catalog.select_source(port, requested, subject=subject)


def open_source(
    port: str, provider: str, *, session: "Session | None" = None, runtime: ProviderRuntime | None = None
) -> Any:
    """Construct a provider's source and check that it implements the port.

    The source must derive from ProviderAdapter and keep the resources it was
    constructed with, so that it cannot leave its server's runtime. Each port
    operation must be a plain function that accepts every call the port's
    protocol allows; a method of the right name with another signature, or one
    returning a coroutine, would fail only when a request reaches it. What an
    operation does when called cannot be checked here.
    """
    registry = runtime.catalog.registry if isinstance(runtime, ProviderRuntime) else get_registry()
    require_providers({provider}, registry)
    source = registry.load_source(port, provider)(session=session, runtime=runtime)
    if not isinstance(source, ProviderAdapter):
        raise ProviderContractError(
            f"Source '{provider}' must derive from ProviderAdapter, which holds its runtime and session"
        )
    try:
        validate_provider_resources(source, runtime=runtime, session=session)
    except ValueError as exc:
        raise ProviderContractError(
            f"Source '{provider}' did not keep the runtime and session it was constructed with"
        ) from exc
    for name, contract in _port_operations(port).items():
        operation = getattr(source, name, None)
        if not callable(operation):
            raise ProviderContractError(f"Source '{provider}' does not implement {port}: missing {name}")
        if iscoroutinefunction(operation) or isgeneratorfunction(operation) or isasyncgenfunction(operation):
            raise ProviderContractError(
                f"Source '{provider}' does not implement {port}: {name} must return its result, "
                "not a coroutine or a generator"
            )
        problem = _call_problem(operation, contract)
        if problem is not None:
            raise ProviderContractError(
                f"Source '{provider}' does not implement {port}: {name} must accept {contract} ({problem})"
            )
    return source


def _port_operations(port: str) -> dict[str, Signature]:
    """Each operation of a port with the calls it allows: no ``self`` and no annotations."""
    operations = {}
    for name, member in vars(PORT_PROTOCOLS.get(port, object)).items():
        if isfunction(member) and not name.startswith("_"):
            parameters = list(signature(member).parameters.values())[1:]
            operations[name] = Signature([item.replace(annotation=Parameter.empty) for item in parameters])
    return operations


def _call_problem(operation: Callable[..., Any], contract: Signature) -> str | None:
    """Why an operation cannot take every call its port allows, or None if it can.

    Three calls cover the contract: only the required arguments, every argument
    as the port declares it, and every argument by name.
    """
    try:
        offered = signature(operation)
    except (TypeError, ValueError):
        return None  # Not introspectable, as some extension callables are; a call will tell.
    parameters = list(contract.parameters.values())
    positional = [item.name for item in parameters if item.kind is Parameter.POSITIONAL_OR_KEYWORD]
    keyword = [item.name for item in parameters if item.kind is Parameter.KEYWORD_ONLY]
    required = {item.name for item in parameters if item.default is Parameter.empty}
    calls = (
        ([name for name in positional if name in required], [name for name in keyword if name in required]),
        (positional, keyword),
        ([], positional + keyword),
    )
    for by_position, by_name in calls:
        try:
            offered.bind(*by_position, **dict.fromkeys(by_name))
        except TypeError as exc:
            return str(exc)
    return None


def _present_values(value: Any) -> Any:
    """The values a result holds now, read without its own serializers."""
    if isinstance(value, BaseModel):
        # A field left out by model_construct stays absent and is reported as missing.
        return {
            name: _present_values(getattr(value, name)) for name in type(value).model_fields if hasattr(value, name)
        }
    if isinstance(value, dict):
        return {key: _present_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_present_values(item) for item in value]
    return value


def _validated(result: BaseModel, model: type[_Result], kind: str, source: str) -> _Result:
    """Rebuild a result as the core model, refusing any value that model does not allow.

    A model is validated when it is built. Assignment, ``model_copy(update=...)``
    and ``model_construct`` are not validated, so a flag, text, or NaN can stand
    where a price belongs and be computed with: True is 1.0 in arithmetic. A
    source may also return a subclass with looser fields, so the rules applied
    are always those of ``model``, never of the result's own class.
    Callers must use the returned model, not the one they were given: only its
    values have the declared types. An unsigned NumPy integer, for example, is
    a valid number, but differences between two of them wrap around.
    """
    try:
        return model.model_validate(_present_values(result))
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()[:3])
    except (ValueError, TypeError) as exc:
        problems = str(exc)
    raise ProviderContractError(f"{kind} source '{source}' returned an invalid {model.__name__} ({problems})")


def check_price_history(
    result: object, *, source: str, ticker: str, period: str, interval: str, extended_hours: bool, adjusted: bool
) -> PriceHistory:
    """Accept a history only if it answers the request that was made."""
    if not isinstance(result, PriceHistory):
        raise ProviderContractError(f"History source '{source}' returned {type(result).__name__}")
    result = _validated(result, PriceHistory, "History", source)
    _check_attribution("History", source, result.source, result.adjustment)
    expected = {
        "symbol": ticker.strip().upper(),
        "period": period,
        "interval": interval,
        "extended_hours": extended_hours,
    }
    for field, value in expected.items():
        actual = getattr(result, field)
        if actual != value:
            raise ProviderContractError(
                f"History source '{source}' answered {field}={actual!r} for a request with {field}={value!r}"
            )
    # The values cannot show which adjustment was applied, so the declared policy must.
    if result.dividend_adjusted != adjusted:
        raise ProviderContractError(
            f"History source '{source}' answered a request with adjusted={adjusted} "
            f"using adjustment policy '{result.adjustment}'"
        )
    dates = [bar.date for bar in result.data_points]
    if not any(bar.close is not None for bar in result.data_points):
        raise DataUnavailableError(f"No usable price history found for symbol '{expected['symbol']}'.")
    if any(moment.utcoffset() is None for moment in dates):
        raise ProviderContractError(f"History source '{source}' reported observations without a timezone")
    # Order and spacing are facts about instants. Datetimes that share a zone
    # compare by wall clock, which repeats an hour when daylight saving ends.
    instants = [moment.astimezone(timezone.utc) for moment in dates]
    if instants != sorted(set(instants)):
        raise ProviderContractError("Price history observations must have unique, increasing timestamps")
    # Built-in sources ask their provider for the exact interval, so whatever spacing comes back is real.
    if source not in BUILTIN_PROVIDERS:
        _check_spacing(instants, source=source, interval=interval)
    return result


def _check_spacing(dates: list[datetime], *, source: str, interval: str) -> None:
    spacing = _INTERVAL_SPACING.get(interval)
    # The last bar may still be forming, so its distance from the previous one says nothing.
    gaps = [later - earlier for earlier, later in zip(dates, dates[1:], strict=False)][:-1]
    if spacing is None or len(gaps) < _MIN_GAPS_FOR_SPACING_CHECK:
        return
    typical = timedelta(seconds=median(gap.total_seconds() for gap in gaps))
    if typical < spacing * _MIN_TYPICAL_SPACING:
        raise ProviderContractError(
            f"History source '{source}' reported observations about {typical} apart for interval {interval!r}"
        )
    for name, coarser in _INTERVAL_SPACING.items():
        if coarser > spacing and _is_regular(gaps, coarser):
            raise ProviderContractError(
                f"History source '{source}' reported observations {name} apart for interval {interval!r}"
            )


def _is_regular(gaps: list[timedelta], spacing: timedelta) -> bool:
    """Whether bars are sampled at a spacing: most are exactly that far apart, and few are closer."""
    tolerance = spacing * _SPACING_TOLERANCE
    exact = sum(abs(gap - spacing) <= tolerance for gap in gaps)
    narrower = sum(gap < spacing - tolerance for gap in gaps)
    return exact >= len(gaps) * _MIN_REGULAR_SHARE and narrower <= len(gaps) * _MAX_NARROWER_SHARE


def check_index_quote(
    result: object, *, source: str, symbol: str | None = None, as_of: str | None = None
) -> GlobalIndexQuote:
    """Accept a quote only if it describes a known benchmark, as that benchmark, from the selected source."""
    if not isinstance(result, GlobalIndexQuote):
        raise ProviderContractError(f"Index source '{source}' returned {type(result).__name__}")
    result = _validated(result, GlobalIndexQuote, "Index", source)
    _check_attribution("Index", source, result.source, result.adjustment)
    benchmark = _BENCHMARKS.get(result.symbol)
    if benchmark is None or (symbol is not None and result.symbol != symbol):
        raise ProviderContractError(
            f"Index source '{source}' answered for '{result.symbol}'"
            + (f" instead of '{symbol}'" if symbol is not None else ", which is not a benchmark")
        )
    if (result.name, result.region) != benchmark:
        raise ProviderContractError(
            f"Index source '{source}' described '{result.symbol}' as {result.name!r} in {result.region!r}; "
            f"it is {benchmark[0]!r} in {benchmark[1]!r}"
        )
    if not math.isfinite(result.value) or result.value <= 0:
        raise ProviderContractError(f"Index source '{source}' reported the level {result.value} for '{result.symbol}'")
    observed = _calendar_date(result.date, f"Index source '{source}' dated '{result.symbol}'")
    if as_of is not None and observed - _calendar_date(as_of, f"Index source '{source}' dated its snapshot") > (
        _MAX_QUOTE_LEAD
    ):
        raise ProviderContractError(
            f"Index source '{source}' dated '{result.symbol}' {result.date}, after its snapshot of {as_of}"
        )
    return result


def check_index_snapshot(result: object, *, source: str) -> GlobalMarketSnapshot:
    """Accept a snapshot only if every benchmark is either quoted once or reported missing."""
    if not isinstance(result, GlobalMarketSnapshot):
        raise ProviderContractError(f"Index source '{source}' returned {type(result).__name__}")
    result = _validated(result, GlobalMarketSnapshot, "Index", source)
    _check_attribution("Index", source, result.source, result.adjustment)
    if not result.indices:
        raise DataUnavailableError("No global index observations are available.")
    symbols = [check_index_quote(quote, source=source, as_of=result.as_of).symbol for quote in result.indices]
    if len(symbols) != len(set(symbols)):
        raise ProviderContractError(f"Index source '{source}' reported a benchmark more than once")
    if len(result.missing_symbols) != len(set(result.missing_symbols)) or set(result.missing_symbols) != (
        _BENCHMARKS.keys() - set(symbols)
    ):
        raise ProviderContractError(f"Index source '{source}' does not account for every benchmark exactly once")
    unexplained = sorted(result.component_errors.keys() - set(result.missing_symbols))
    if unexplained:
        raise ProviderContractError(
            f"Index source '{source}' reported errors for benchmarks that are not missing: {', '.join(unexplained)}"
        )
    return result


def _calendar_date(value: str, subject: str) -> date:
    """The calendar date that begins an ISO date or timestamp string."""
    try:
        return date.fromisoformat(iso_calendar_date(value[:10]))
    except ValueError:
        raise ProviderContractError(f"{subject} {value!r}, which does not begin with an ISO date") from None


def _check_attribution(kind: str, selected: str, reported: str, adjustment: str) -> None:
    if reported != selected:
        raise ProviderContractError(f"{kind} source '{selected}' reported observations from '{reported}'")
    if not adjustment.startswith(f"{selected}_"):
        raise ProviderContractError(f"{kind} source '{selected}' reported adjustment policy '{adjustment}'")
