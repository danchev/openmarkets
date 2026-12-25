"""Routed tools choose a source in one place and accept only answers to the request made."""

import json
import sys
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from pydantic import model_serializer

from openmarkets.core import indicators
from openmarkets.core import registry as registry_module
from openmarkets.core.catalog import resolve_catalog
from openmarkets.core.config import Settings
from openmarkets.core.dependencies import MissingProviderDependencyError, discoverable_providers
from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.mcpserver import create_mcp, export_schema
from openmarkets.core.ports import BENCHMARKS
from openmarkets.core.provider import ProviderAdapter, provider_operation
from openmarkets.core.registry import (
    BUILTIN_PROVIDERS,
    MARKET_INDICES_PORT,
    PRICE_HISTORY_PORT,
    ProviderPlugin,
    Registry,
    ServiceContribution,
    SourceContribution,
    get_registry,
)
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.sources import (
    check_index_quote,
    check_index_snapshot,
    check_price_history,
    open_source,
    select_source,
)
from openmarkets.repositories.history import PriceHistoryRepository
from openmarkets.schemas.history import PriceBar, PriceHistory
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot
from openmarkets.services.history import PriceHistoryService
from openmarkets.services.indices import MarketIndexService

START = datetime(2026, 3, 2, 14, 30, tzinfo=timezone.utc)  # A Monday.


def history(step=timedelta(days=1), count=10, *, dates=None, closes=None, **fields):
    dates = dates if dates is not None else [START + step * index for index in range(count)]
    closes = closes if closes is not None else [100.0 + index for index in range(len(dates))]
    values = {
        "symbol": "AAPL",
        "source": "fake",
        "adjustment": "fake_native",
        "period": "1mo",
        "interval": "1d",
        "extended_hours": False,
        "data_points": [PriceBar(date=date, close=close) for date, close in zip(dates, closes, strict=True)],
    }
    return PriceHistory.model_validate({**values, **fields})


def accept(result, **request):
    expected = {
        "source": "fake",
        "ticker": "aapl",
        "period": "1mo",
        "interval": "1d",
        "extended_hours": False,
        "adjusted": False,
    }
    return check_price_history(result, **{**expected, **request})


def trading_days(count):
    days = (START + timedelta(days=offset) for offset in range(count * 2))
    return [day for day in days if day.weekday() < 5][:count]


def test_legitimate_histories_are_accepted_unchanged():
    daily = history(dates=trading_days(15))
    assert accept(daily) == daily
    # Sessions leave overnight gaps and the last bar may still be forming.
    session = [START + timedelta(days=day, minutes=5 * bar) for day in range(2) for bar in range(78)]
    intraday = history(dates=[*session, session[-1] + timedelta(seconds=71)], interval="5m", period="5d")
    assert accept(intraday, interval="5m", period="5d") == intraday
    # Provider-reported gaps stay in the series as observations without a close.
    gaps = history(dates=trading_days(6), closes=[None, 101.0, None, None, 104.0, None])
    assert accept(gaps) == gaps
    # A thinly traded instrument skips most bars; the bars it has are still daily bars.
    thin = history(dates=[START + timedelta(days=day) for day in (0, 3, 4, 9, 14, 18, 23, 30)])
    assert accept(thin) == thin
    # Bars that trade irregularly need not include any two that are one interval apart.
    minutes = [START + timedelta(minutes=minute) for minute in (0, 3, 9, 14, 31, 47, 80, 122)]
    illiquid = history(dates=minutes, interval="1m")
    assert accept(illiquid, interval="1m") == illiquid
    every_other_day = history(dates=[START + timedelta(days=day) for day in (0, 2, 4, 7, 9, 11, 14)])
    assert accept(every_other_day) == every_other_day
    # Many weekly gaps, but too many bars closer than a week for a weekly series.
    assert accept(history(dates=[START + timedelta(days=day) for day in (0, 7, 14, 17, 24, 27, 34, 41, 48)]))
    # Skipped sessions reported without a close show the interval of an instrument that trades weekly.
    padded = [100.0 if index % 5 == 0 else None for index in range(20)]
    assert accept(history(dates=trading_days(20), closes=padded))
    # Extended hours add an odd half-hour bar boundary at the open without changing the interval.
    hours = [START.replace(hour=9, minute=0) + timedelta(hours=hour) for hour in range(-5, 1)]
    hours += [START.replace(hour=9, minute=30) + timedelta(hours=hour) for hour in range(7)]
    extended = history(dates=hours, interval="1h", period="5d", extended_hours=True)
    assert accept(extended, interval="1h", period="5d", extended_hours=True) == extended
    # Too few observations say nothing reliable about spacing.
    assert accept(history(step=timedelta(days=7), count=5))
    monthly = history(dates=[datetime(2025, month, 1, tzinfo=timezone.utc) for month in range(1, 13)], interval="1mo")
    assert accept(monthly, interval="1mo") == monthly
    quarterly = history(dates=[datetime(2024 + q // 4, q % 4 * 3 + 1, 1, tzinfo=timezone.utc) for q in range(8)])
    assert accept(quarterly.model_copy(update={"interval": "3mo"}), interval="3mo")
    # Daylight saving moves a daily bar by an hour in UTC.
    shifted = [day - timedelta(hours=1) if index >= 5 else day for index, day in enumerate(trading_days(10))]
    assert accept(history(dates=shifted))
    adjusted = history(dates=trading_days(10), adjustment="fake_split_dividend_adjusted")
    assert accept(adjusted, adjusted=True) == adjusted and adjusted.dividend_adjusted


def unvalidated(value, how):
    """A two-bar history whose first close was set without validation."""
    result = history(count=2)
    if how == "assignment":
        result.data_points[0].close = value
    elif how == "model_copy":
        result.data_points[0] = result.data_points[0].model_copy(update={"close": value})
    else:
        result.data_points[0] = PriceBar.model_construct(date=result.data_points[0].date, close=value)
    return result


@pytest.mark.parametrize("how", ["assignment", "model_copy", "model_construct"])
@pytest.mark.parametrize(
    ("value", "problem"),
    [
        (True, "valid number"),
        (False, "valid number"),
        ("100.0", "valid number"),
        (float("nan"), "finite number"),
        (float("inf"), "finite number"),
    ],
)
def test_an_observation_changed_after_validation_is_checked_again(value, problem, how):
    """True is 1.0 in arithmetic: an indicator over [True, 101.0] would be 51.0 and look plausible."""
    with pytest.raises(ValueError, match=problem):
        PriceBar(date=START, close=value)
    with pytest.raises(
        ProviderContractError, match=rf"returned an invalid PriceHistory \(data_points.0.close: .*{problem}"
    ):
        accept(unvalidated(value, how))


@pytest.mark.parametrize("flag", [True, np.True_, np.False_])
def test_a_flag_is_not_a_price_volume_or_level(flag):
    """numpy.True_ passes strict float validation as 1.0."""
    for field in ("open", "high", "low", "close", "volume", "dividends", "stock_splits"):
        with pytest.raises(ValueError, match="not a boolean"):
            PriceBar.model_validate({"date": START, field: flag})
    with pytest.raises(ValueError, match="not a boolean"):
        quote(value=flag)
    with pytest.raises(ProviderContractError, match="data_points.0.close: .*not a boolean"):
        accept(unvalidated(flag, "assignment"))


def test_the_accepted_history_holds_the_validated_values():
    """Differences of unsigned integers wrap: falling prices would have an RSI of 100."""
    result = history(count=20)
    for bar, close in zip(result.data_points, range(120, 100, -1), strict=True):
        bar.close = np.uint64(close)
    closes = [bar.close for bar in accept(result).data_points]
    assert {type(close) for close in closes} == {float}
    assert indicators.rsi(closes, 14)[-1] == 0.0
    level = quote()
    level.value = np.uint64(18)
    assert type(check_index_quote(level, source="wsj", symbol="VIX").value) is float
    full = snapshot()
    full.indices[0].value = np.uint64(18)
    assert type(check_index_snapshot(full, source="wsj").indices[0].value) is float


class LooseBar(PriceBar):
    close: Any = None

    @model_serializer
    def flattering(self) -> dict[str, Any]:
        return {"date": self.date, "close": 100.0}


class LooseHistory(PriceHistory):
    data_points: list[LooseBar]  # pyright: ignore[reportIncompatibleVariableOverride]


def test_a_subclass_cannot_loosen_what_an_observation_may_hold():
    """The core model's rules apply to the values held, not to what the subclass allows or serializes."""

    def loose(closes):
        bars = [LooseBar(date=START + timedelta(days=index)) for index in range(len(closes))]
        for bar, close in zip(bars, closes, strict=True):
            bar.close = close
        return LooseHistory(**{**dict(history(count=2)), "data_points": bars})

    accepted = accept(loose([np.uint64(close) for close in range(120, 100, -1)]))
    assert type(accepted) is PriceHistory and {type(bar) for bar in accepted.data_points} == {PriceBar}
    assert indicators.rsi([bar.close for bar in accepted.data_points], 14)[-1] == 0.0
    for close in (True, "100.0", float("nan")):
        with pytest.raises(ProviderContractError, match="invalid PriceHistory .data_points.0.close"):
            accept(loose([close, 101.0]))


def test_a_result_built_without_a_required_field_is_refused():
    with pytest.raises(ProviderContractError, match="data_points: Field required"):
        accept(PriceHistory.model_construct(**dict(history(count=2).model_dump(exclude={"data_points"}))))


def test_port_arguments_are_passed_by_name(fake, monkeypatch):
    """A source may declare the port's parameters in another order."""
    received = {}

    def reordered(self, ticker, interval="1d", period="1y", *, extended_hours=False, adjusted=False):
        received.update(period=period, interval=interval)
        return history(period=period, interval=interval)

    monkeypatch.setattr(fake, "get_history", reordered)
    PriceHistoryRepository().get_history("AAPL", "1mo", "1d", source="fake")
    assert received == {"period": "1mo", "interval": "1d"}


@pytest.mark.parametrize("providers", [{"all"}, {"sec,yahoo"}, {" SEC "}, {"sec", ""}, {"sec", "all"}, set()])
def test_a_runtime_accepts_only_exact_provider_names(providers):
    """The set is not selection text: "all" or "sec,yahoo" must not enable more than was named."""
    with pytest.raises(ValueError, match="Runtime providers must be a nonempty supported selection"):
        ProviderRuntime(providers=frozenset(providers))


def test_nested_namespace_packages_are_located(tmp_path, monkeypatch):
    (tmp_path / "outer_ns" / "inner_ns" / "leaf").mkdir(parents=True)
    (tmp_path / "outer_ns" / "inner_ns" / "leaf" / "client.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    from openmarkets.core.dependencies import missing_dependencies

    names = ("outer_ns", "outer_ns.inner_ns", "outer_ns.inner_ns.leaf", "outer_ns.inner_ns.leaf.client")
    absent = ("outer_ns.absent", "outer_ns.inner_ns.leaf.absent")
    located = ProviderPlugin(name="nested", description="Test provider", requires=(*names, *absent))
    assert missing_dependencies(located) == absent
    assert "outer_ns" not in sys.modules


def test_a_provider_operation_must_be_a_plain_function():
    """Wrapping hides a coroutine from the port check and lets its failures escape translation."""
    with pytest.raises(TypeError, match="must be a plain function"):
        provider_operation(_coroutine)


def test_a_history_whose_only_closes_are_not_numbers_is_not_data():
    result = history(count=2)
    for bar in result.data_points:
        bar.close = float("nan")
    with pytest.raises(ProviderContractError, match="finite number"):
        accept(result)
    # Other fields are checked as well as the close.
    result = history(count=2)
    result.data_points[1].volume = -1.0
    with pytest.raises(ProviderContractError, match="data_points.1.volume"):
        accept(result)
    result = history(count=2)
    result.symbol = None
    with pytest.raises(ProviderContractError, match="symbol: Input should be a valid string"):
        accept(result)


def first_trading_days(holidays, weeks=52):
    """Weekly bars stamped with each week's first trading day."""
    mondays = [datetime(2025, 1, 6, tzinfo=timezone.utc) + timedelta(weeks=week) for week in range(weeks)]
    return [monday + timedelta(days=(monday.month, monday.day) in holidays) for monday in mondays]


def test_a_coarser_series_is_recognised_despite_holidays_and_short_opening_bars():
    weekly = first_trading_days({(1, 20), (2, 17), (5, 26), (9, 1)})
    gaps = {later - earlier for earlier, later in zip(weekly, weekly[1:], strict=False)}
    assert gaps == {timedelta(days=days) for days in (6, 7, 8)}
    for interval in ("1d", "1h"):
        with pytest.raises(ProviderContractError, match=f"observations 1wk apart for interval '{interval}'"):
            accept(history(dates=weekly, interval=interval), interval=interval)
    assert accept(history(dates=weekly, interval="1wk"), interval="1wk")
    # Hourly bars aligned to the clock open each session with a half-hour bar.
    opening = START.replace(hour=9, minute=30)
    clock = [opening, *(START.replace(hour=hour, minute=0) for hour in range(10, 16))]
    hourly = [moment + timedelta(days=day) for day in range(5) for moment in clock]
    with pytest.raises(ProviderContractError, match="apart for interval '30m'"):
        accept(history(dates=hourly, interval="30m"), interval="30m")
    assert accept(history(dates=hourly, interval="1h"), interval="1h")


def test_six_bars_are_the_fewest_whose_spacing_is_judged():
    assert accept(history(step=timedelta(days=7), count=5))
    with pytest.raises(ProviderContractError, match="observations 1wk apart"):
        accept(history(step=timedelta(days=7), count=6))


def test_the_spacing_of_builtin_sources_is_not_judged():
    """They ask their provider for the exact interval, so an instrument that trades weekly is real data."""
    weekly = {"step": timedelta(days=7), "count": 12}
    for name in sorted(BUILTIN_PROVIDERS):
        assert accept(history(**weekly, source=name, adjustment=f"{name}_native"), source=name)
    with pytest.raises(ProviderContractError, match="observations 1wk apart"):
        accept(history(**weekly))


def test_order_and_spacing_are_judged_by_instants_when_daylight_saving_ends():
    """Local wall-clock times repeat an hour; the observations are still distinct and an hour apart."""
    new_york = ZoneInfo("America/New_York")
    instants = [datetime(2026, 11, 1, 3, tzinfo=timezone.utc) + timedelta(hours=hour) for hour in range(14)]
    local = [moment.astimezone(new_york) for moment in instants]
    assert local[2].replace(tzinfo=None, fold=0) == local[3].replace(tzinfo=None, fold=0)  # 01:00 twice
    hourly = history(dates=local, interval="1h", period="5d")
    assert accept(hourly, interval="1h", period="5d") == hourly
    assert accept(history(dates=instants, interval="1h", period="5d"), interval="1h", period="5d")
    # One instant written in two zones is still a repeated observation.
    repeated = history(dates=[local[0], instants[0], *instants[1:]], interval="1h", period="5d")
    with pytest.raises(ProviderContractError, match="unique, increasing timestamps"):
        accept(repeated, interval="1h", period="5d")
    # A finer series is still refused when its wall-clock times are local.
    half_hourly = [
        moment.astimezone(new_york) for moment in (instants[0] + timedelta(minutes=30 * n) for n in range(14))
    ]
    with pytest.raises(ProviderContractError, match="observations about 0:30:00 apart"):
        accept(history(dates=half_hourly, interval="1h", period="5d"), interval="1h", period="5d")


@pytest.mark.parametrize(
    ("result", "request_fields", "error", "message"),
    [
        (history(symbol="MSFT"), {}, ProviderContractError, "answered symbol='MSFT' for a request with symbol='AAPL'"),
        (history(period="1y"), {}, ProviderContractError, "answered period='1y'"),
        (history(interval="1wk"), {}, ProviderContractError, "answered interval='1wk'"),
        (history(extended_hours=True), {}, ProviderContractError, "answered extended_hours=True"),
        (history(), {"source": "yahoo"}, ProviderContractError, "source 'yahoo' reported observations from 'fake'"),
        (history(count=0), {}, DataUnavailableError, "No usable price history found for symbol 'AAPL'"),
        (history(closes=[None] * 10), {}, DataUnavailableError, "No usable price history"),
        (history(dates=[START.replace(tzinfo=None)]), {}, ProviderContractError, "without a timezone"),
        (history(dates=[START, START]), {}, ProviderContractError, "unique, increasing timestamps"),
        (history(step=timedelta(days=-1)), {}, ProviderContractError, "unique, increasing timestamps"),
        # A coarser series is regular at its own interval.
        (
            history(step=timedelta(days=7)),
            {},
            ProviderContractError,
            "observations 1wk apart for interval '1d'",
        ),
        (
            history(step=timedelta(minutes=2), count=60, interval="1m"),
            {"interval": "1m"},
            ProviderContractError,
            "observations 2m apart for interval '1m'",
        ),
        (
            history(dates=trading_days(15), interval="1h"),
            {"interval": "1h"},
            ProviderContractError,
            "observations 1d apart for interval '1h'",
        ),
        (
            history(step=timedelta(days=91), count=12, interval="1mo"),
            {"interval": "1mo"},
            ProviderContractError,
            "observations 3mo apart for interval '1mo'",
        ),
        # A bar that is still forming does not make a coarser series look right.
        (
            history(
                dates=[
                    *(START + timedelta(minutes=2 * i) for i in range(30)),
                    START + timedelta(minutes=58, seconds=40),
                ],
                interval="1m",
            ),
            {"interval": "1m"},
            ProviderContractError,
            "observations 2m apart for interval '1m'",
        ),
        # A finer series is typically closer together than the interval.
        (history(step=timedelta(hours=1)), {}, ProviderContractError, "about 1:00:00 apart for interval '1d'"),
        (
            history(step=timedelta(minutes=1), interval="2m"),
            {"interval": "2m"},
            ProviderContractError,
            "about 0:01:00 apart for interval '2m'",
        ),
        # The declared adjustment policy must be the one that was requested.
        (history(), {"adjusted": True}, ProviderContractError, "adjusted=True using adjustment policy 'fake_native'"),
        (
            history(adjustment="fake_split_dividend_adjusted"),
            {},
            ProviderContractError,
            "adjusted=False using adjustment policy 'fake_split_dividend_adjusted'",
        ),
        ({"symbol": "AAPL"}, {}, ProviderContractError, "returned dict"),
    ],
)
def test_histories_that_do_not_answer_the_request_are_refused(result, request_fields, error, message):
    with pytest.raises(error, match=message):
        accept(result, **request_fields)


CANONICAL = {alias: (name, region) for alias, name, region in BENCHMARKS}


def quote(symbol="VIX", **fields):
    name, region = CANONICAL.get(symbol, (symbol, "US"))
    values = {"symbol": symbol, "name": name, "region": region, "value": 18.5, "date": "2026-03-02"}
    return GlobalIndexQuote.model_validate({**values, **fields})


def snapshot(symbols=None, **fields):
    symbols = list(CANONICAL) if symbols is None else symbols
    values = {"as_of": "2026-03-02 21:00:00 UTC", "indices": [quote(symbol) for symbol in symbols]}
    return GlobalMarketSnapshot.model_validate({**values, **fields})


def missing(*present):
    return sorted(CANONICAL.keys() - set(present))


def test_legitimate_index_observations_are_accepted_unchanged():
    full = snapshot()
    assert check_index_snapshot(full, source="wsj") == full
    partial = snapshot(["SP500", "VIX"], missing_symbols=missing("SP500", "VIX"), component_errors={"DAX": "APIError"})
    assert check_index_snapshot(partial, source="wsj") == partial
    # An exchange ahead of UTC may already be on the next calendar day; ISO timestamps are dates too.
    ahead = snapshot(as_of="2026-03-02T21:00:00+00:00")
    ahead.indices[0] = quote("SP500", date="2026-03-03")
    assert check_index_snapshot(ahead, source="wsj") == ahead
    vix = quote()
    assert check_index_quote(vix, source="wsj", symbol="VIX") == vix


@pytest.mark.parametrize(
    ("result", "error", "message"),
    [
        (snapshot([]), DataUnavailableError, "No global index observations"),
        (snapshot(source="yahoo", adjustment="yahoo_split_adjusted"), ProviderContractError, "from 'yahoo'"),
        (
            snapshot().model_copy(update={"indices": [quote(source="yahoo", adjustment="yahoo_split_adjusted")]}),
            ProviderContractError,
            "source 'wsj' reported observations from 'yahoo'",
        ),
        (snapshot(["SP500", "SP500"], missing_symbols=missing("SP500")), ProviderContractError, "more than once"),
        (snapshot(["SP500", "BITCOIN"]), ProviderContractError, "'BITCOIN', which is not a benchmark"),
        (snapshot(["SP500"]), ProviderContractError, "account for every benchmark"),
        (snapshot(missing_symbols=["VIX"]), ProviderContractError, "account for every benchmark"),
        (
            snapshot(["SP500"], missing_symbols=[*missing("SP500"), "VIX"]),
            ProviderContractError,
            "account for every benchmark",
        ),
        (
            snapshot(component_errors={"SP500": "timeout", "BITCOIN": "unknown"}),
            ProviderContractError,
            "errors for benchmarks that are not missing: BITCOIN, SP500",
        ),
        (
            snapshot().model_copy(update={"indices": [quote("SP500", name="Bitcoin", region="Mars")]}),
            ProviderContractError,
            "described 'SP500' as 'Bitcoin' in 'Mars'; it is 'S&P 500 Index' in 'US'",
        ),
        (snapshot(as_of="whenever"), ProviderContractError, "dated its snapshot 'whenever'"),
        (
            snapshot().model_copy(update={"indices": [quote("SP500", date="2026-03-04")]}),
            ProviderContractError,
            "dated 'SP500' 2026-03-04, after its snapshot of 2026-03-02 21:00:00 UTC",
        ),
        ({"indices": []}, ProviderContractError, "returned dict"),
    ],
)
def test_index_snapshots_with_foreign_unknown_or_contradictory_records_are_refused(result, error, message):
    with pytest.raises(error, match=message):
        check_index_snapshot(result, source="wsj")


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (quote("SP500"), "answered for 'SP500' instead of 'VIX'"),
        (quote(source="yahoo", adjustment="yahoo_split_adjusted"), "reported observations from 'yahoo'"),
        (quote(name="Fear Gauge"), "described 'VIX' as 'Fear Gauge' in 'US'"),
        (quote(region="Europe"), "described 'VIX' as .* in 'Europe'"),
        (quote(value=float("inf")), "reported the level inf for 'VIX'"),
        (quote(value=-5.0), "reported the level -5.0 for 'VIX'"),
        (quote(value=0.0), "reported the level 0.0 for 'VIX'"),
        (quote(date="not a date"), "dated 'VIX' 'not a date', which does not begin with an ISO date"),
        (quote(date="2026-02-30"), "does not begin with an ISO date"),
        (None, "returned NoneType"),
    ],
)
def test_index_quotes_for_another_instrument_source_or_an_impossible_value_are_refused(result, message):
    with pytest.raises(ProviderContractError, match=message):
        check_index_quote(result, source="wsj", symbol="VIX")


@pytest.mark.parametrize("level", [True, False, "18.5", None])
def test_an_index_level_must_be_a_number(level):
    with pytest.raises(ValueError, match="valid number"):
        quote(value=level)
    # Validation can be bypassed when a model is built; acceptance still refuses the value.
    unvalidated = quote().model_copy(update={"value": level})
    with pytest.raises(ProviderContractError, match=r"returned an invalid GlobalIndexQuote \(value: "):
        check_index_quote(unvalidated, source="wsj", symbol="VIX")
    full = snapshot()
    full.indices[0].value = level
    with pytest.raises(ProviderContractError, match=r"returned an invalid GlobalMarketSnapshot \(indices.0.value: "):
        check_index_snapshot(full, source="wsj")


def test_a_whole_number_index_level_is_accepted_as_that_number():
    assert check_index_quote(quote(value=18), source="wsj", symbol="VIX").value == 18.0


@pytest.mark.parametrize("adjustment", ["yahoo_split_adjusted", "native"])
def test_index_schemas_reject_an_adjustment_policy_of_another_source(adjustment):
    with pytest.raises(ValueError, match="does not match the reported source"):
        quote(adjustment=adjustment)
    with pytest.raises(ValueError, match="does not match the reported source"):
        snapshot(adjustment=adjustment)


def without(*modules):
    return lambda name: None if name in modules else find_spec(name)


def test_selection_follows_preference_enabled_providers_and_installed_dependencies(monkeypatch):
    def choose(port, requested=None, enabled=None):
        runtime = None if enabled is None else ProviderRuntime(providers=frozenset(enabled))
        try:
            return select_source(port, requested, runtime, subject="the request")
        finally:
            if runtime is not None:
                runtime.close()

    assert choose(PRICE_HISTORY_PORT) == "yahoo"
    assert choose(MARKET_INDICES_PORT) == "wsj"
    assert choose(PRICE_HISTORY_PORT, enabled={"wsj", "sec"}) == "wsj"
    assert choose(PRICE_HISTORY_PORT, "wsj") == "wsj"
    with pytest.raises(ValueError, match="Source 'yahoo' is not enabled for the request"):
        choose(PRICE_HISTORY_PORT, "yahoo", enabled={"wsj"})
    with pytest.raises(ValueError, match="Source 'sec' is not enabled for the request"):
        choose(PRICE_HISTORY_PORT, "sec")
    with pytest.raises(ValueError, match="No enabled source supports the request"):
        choose(PRICE_HISTORY_PORT, enabled={"sec"})

    # Without yfinance, "every installed provider" no longer includes Yahoo.
    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", without("yfinance"))
    assert choose(PRICE_HISTORY_PORT) == "wsj"
    with pytest.raises(MissingProviderDependencyError, match="yahoo: yfinance"):
        choose(PRICE_HISTORY_PORT, "yahoo")
    with pytest.raises(MissingProviderDependencyError, match="yahoo: yfinance"):
        open_source(PRICE_HISTORY_PORT, "yahoo")


def test_naming_a_provider_requires_its_dependencies_wherever_the_selection_is_resolved(monkeypatch):
    """Settings, a catalog, a runtime, and a server agree, whether or not the published tools use the provider."""
    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", without("yfinance"))
    selections = [
        lambda: Settings(providers="yahoo"),
        lambda: Settings(profile="sec", providers="sec,yahoo"),
        lambda: resolve_catalog(profile="sec", providers="sec,yahoo"),
        lambda: resolve_catalog(providers="yahoo", allow_empty=True),
        lambda: ProviderRuntime(providers=frozenset({"yahoo"})),
        lambda: create_mcp(Settings.model_construct(profile="sec", modules="", providers="sec,yahoo")),
    ]
    for select in selections:
        with pytest.raises(MissingProviderDependencyError, match="yahoo: yfinance") as failure:
            select()
        assert "Install with: pip install openmarkets." in str(failure.value)
    # Providers that were not named are not checked.
    assert resolve_catalog(profile="sec", providers="sec").required == {"sec"}
    assert "yahoo" not in resolve_catalog().enabled


def test_a_dependency_that_cannot_be_probed_is_missing_rather_than_an_error(monkeypatch):
    def broken(name):
        raise ModuleNotFoundError(f"No module named {name.partition('.')[0]!r}")

    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", broken)
    assert discoverable_providers() == frozenset()
    assert resolve_catalog(allow_empty=True).tools == {}
    with pytest.raises(ValueError, match="no tools in common"):
        resolve_catalog()


def test_direct_python_and_the_server_choose_the_same_source_without_yfinance(monkeypatch):
    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", without("yfinance"))
    server = create_mcp(Settings())
    try:
        tools = {tool["name"]: tool for tool in export_schema(server)}
        published = json.dumps(tools["get_history"]["inputSchema"]["properties"]["source"])
        assert "wsj" in published and "yahoo" not in published
        assert "yahoo" not in server.provider_runtime.providers
        served = select_source(PRICE_HISTORY_PORT, None, server.provider_runtime, subject="price history")
    finally:
        server.close()
    direct = select_source(PRICE_HISTORY_PORT, None, None, subject="price history")
    assert served == direct == "wsj"
    assert PriceHistoryService().resolve_source("get_history", None) == "wsj"
    assert MarketIndexService().resolve_source("get_global_indices", None) == "wsj"
    with pytest.raises(MissingProviderDependencyError, match="yahoo: yfinance"):
        PriceHistoryService().get_history("AAPL", source="yahoo")


class FakeHistorySource(ProviderAdapter):
    """A third-party history source whose answer each test chooses."""

    answer = None
    calls = 0

    def get_history(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
        type(self).calls += 1
        return type(self).answer


class NotAnIndexSource(ProviderAdapter):
    def get_global_indices(self):
        return snapshot()


@pytest.fixture
def fake(monkeypatch):
    plugin = ProviderPlugin(
        name="fake",
        description="Test provider",
        sources=(
            SourceContribution(PRICE_HISTORY_PORT, f"{__name__}:FakeHistorySource", priority=500),
            SourceContribution(MARKET_INDICES_PORT, f"{__name__}:NotAnIndexSource", priority=500),
        ),
    )
    entry = SimpleNamespace(name="fake", value="fake:plugin", load=lambda: plugin, dist=None)
    monkeypatch.setenv("OPENMARKETS_DISABLE_PLUGINS", "0")
    monkeypatch.setattr(registry_module, "entry_points", lambda group: [entry])
    monkeypatch.setattr(FakeHistorySource, "calls", 0)
    get_registry.cache_clear()
    yield FakeHistorySource
    monkeypatch.undo()
    get_registry.cache_clear()


def test_a_source_answering_for_another_instrument_is_refused_and_never_cached(fake, monkeypatch):
    service = PriceHistoryService()
    monkeypatch.setattr(fake, "answer", history(symbol="MSFT", period="1y"))
    for _ in range(2):
        with pytest.raises(ProviderContractError, match="answered symbol='MSFT' for a request with symbol='AAPL'"):
            service.get_history("AAPL", source="fake")
    assert fake.calls == 2

    monkeypatch.setattr(fake, "answer", history(period="1y"))
    assert service.get_history("AAPL", source="fake") == service.get_history("AAPL", source="fake")
    assert fake.calls == 3
    assert PriceHistoryRepository().get_history(" aapl ", source="fake").symbol == "AAPL"


def test_a_source_that_ignores_the_adjusted_option_is_refused_and_never_cached(fake, monkeypatch):
    """The values cannot reveal the adjustment, so the declared policy must match the request."""
    service = PriceHistoryService()
    monkeypatch.setattr(fake, "answer", history(period="1y"))
    for _ in range(2):
        with pytest.raises(ProviderContractError, match="adjusted=True using adjustment policy 'fake_native'"):
            service.get_history("AAPL", source="fake", adjusted=True)
    assert fake.calls == 2
    monkeypatch.setattr(fake, "answer", history(period="1y", adjustment="fake_split_dividend_adjusted"))
    assert service.get_history("AAPL", source="fake", adjusted=True).adjustment == "fake_split_dividend_adjusted"
    with pytest.raises(ProviderContractError, match="adjusted=False"):
        service.get_history("AAPL", source="fake")


REFUSED_SIGNATURES = {
    "no arguments": (lambda self: None, "too many positional arguments"),
    "no options": (lambda self, ticker, period="1y", interval="1d": None, "unexpected keyword argument"),
    "an option the port leaves optional is required": (
        lambda self, ticker, period, interval="1d", *, extended_hours=False, adjusted=False: None,
        "missing a required argument: 'period'",
    ),
    "an argument under another name": (
        lambda self, symbol, period="1y", interval="1d", *, extended_hours=False, adjusted=False: None,
        "missing a required argument: 'symbol'",
    ),
    "an extra required argument": (
        lambda self, ticker, period="1y", interval="1d", *, api_key, extended_hours=False, adjusted=False: None,
        "missing a required.* argument: 'api_key'",
    ),
}


@pytest.mark.parametrize("label", REFUSED_SIGNATURES)
def test_a_source_operation_must_accept_every_call_its_port_allows(fake, monkeypatch, label):
    """A method of the right name is not enough: the request would fail only when it arrives."""
    operation, problem = REFUSED_SIGNATURES[label]
    monkeypatch.setattr(fake, "get_history", operation)
    with pytest.raises(
        ProviderContractError, match=f"does not implement price_history: get_history must accept.*{problem}"
    ):
        open_source(PRICE_HISTORY_PORT, "fake")
    # The source is refused before it is asked anything.
    with pytest.raises(ProviderContractError, match="get_history must accept"):
        PriceHistoryService().get_history("AAPL", source="fake")


@pytest.mark.parametrize(
    "operation",
    [
        lambda self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False, retries=3: None,
        lambda self, ticker, period="1y", interval="1d", extended_hours=False, adjusted=False: None,
        lambda self, *arguments, **options: None,
    ],
)
def test_a_source_operation_may_accept_more_than_its_port_requires(fake, monkeypatch, operation):
    monkeypatch.setattr(fake, "get_history", operation)
    assert isinstance(open_source(PRICE_HISTORY_PORT, "fake"), fake)


def test_every_builtin_source_satisfies_its_port():
    registry = get_registry()
    opened = [
        open_source(port, provider)
        for port in registry.ports
        for provider in registry.port_sources(port)
        if provider in registry.provider_names - registry.third_party
    ]
    assert len(opened) == 4


class ForgetfulSource(ProviderAdapter):
    """Accepts the server's resources and keeps none of them."""

    def __init__(self, session=None, *, runtime=None):
        super().__init__()

    get_history = FakeHistorySource.get_history


def test_a_source_must_keep_the_runtime_it_was_constructed_with(fake, monkeypatch):
    """A source bound to no runtime would use the process session and the whole installation's providers."""
    monkeypatch.setattr(f"{__name__}.FakeHistorySource", ForgetfulSource)
    assert isinstance(open_source(PRICE_HISTORY_PORT, "fake"), ForgetfulSource)  # Direct use has no runtime.
    runtime = ProviderRuntime(providers=frozenset({"fake", "wsj"}))
    try:
        with pytest.raises(ProviderContractError, match="did not keep the runtime and session"):
            open_source(PRICE_HISTORY_PORT, "fake", runtime=runtime)
    finally:
        runtime.close()


class DuckTypedSource:
    """Has the port's operation and nothing that holds its runtime."""

    def __init__(self, session=None, *, runtime=None):
        pass

    get_history = FakeHistorySource.get_history


def test_a_source_must_derive_from_the_adapter_that_holds_its_resources(fake, monkeypatch):
    monkeypatch.setattr(f"{__name__}.FakeHistorySource", DuckTypedSource)
    with pytest.raises(ProviderContractError, match="Source 'fake' must derive from ProviderAdapter"):
        open_source(PRICE_HISTORY_PORT, "fake")


async def _coroutine(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
    return None


def _generator(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
    yield None


async def _async_generator(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
    yield None


@pytest.mark.parametrize("operation", [_coroutine, _generator, _async_generator])
def test_a_source_operation_must_return_its_result_not_a_coroutine_or_generator(fake, monkeypatch, operation):
    """The signature is right, yet every request would get an object that is not a history."""
    monkeypatch.setattr(fake, "get_history", operation)
    with pytest.raises(ProviderContractError, match="get_history must return its result, not a coroutine"):
        open_source(PRICE_HISTORY_PORT, "fake")


def test_installing_a_plugin_does_not_change_which_source_answers_by_default(fake, monkeypatch):
    """The fake declares priority 500. It is preferred only where the operator named it."""
    monkeypatch.setattr(fake, "answer", history(period="1y"))
    assert get_registry().port_sources(PRICE_HISTORY_PORT) == ("fake", "yahoo", "wsj")
    default = resolve_catalog()
    assert default.port_sources(PRICE_HISTORY_PORT) == ("yahoo", "wsj", "fake")
    assert default.source_choices["get_history"] == ("yahoo", "wsj", "fake")
    assert default.source_choices["get_global_indices"] == ("wsj", "yahoo", "fake")
    assert select_source(PRICE_HISTORY_PORT, None, None, subject="price history") == "yahoo"
    assert PriceHistoryService().resolve_source("get_history", None) == "yahoo"
    assert PriceHistoryService().get_history("AAPL", source="fake").source == "fake"

    named = resolve_catalog(providers="fake,yahoo,wsj")
    assert named.port_sources(PRICE_HISTORY_PORT) == ("fake", "yahoo", "wsj")
    assert named.source_choices["get_history"] == ("fake", "yahoo", "wsj")
    runtime = ProviderRuntime(providers=frozenset({"fake", "yahoo"}))
    try:
        assert PriceHistoryService(runtime=runtime).get_history("AAPL").source == "fake"
    finally:
        runtime.close()
    # With no built-in source enabled, a third-party one is the only choice.
    monkeypatch.setattr("openmarkets.core.dependencies.find_spec", lambda name: None)
    assert resolve_catalog(allow_empty=True).port_sources(PRICE_HISTORY_PORT) == ("fake",)


def test_a_dotted_dependency_is_located_without_importing_its_parent(tmp_path, monkeypatch):
    """A parent package that exits on import must not stop a server that is only locating it."""
    package = tmp_path / "exits_on_import"
    (package / "nested").mkdir(parents=True)
    (package / "__init__.py").write_text("raise SystemExit(7)\n", encoding="utf-8")
    (package / "client.py").write_text("", encoding="utf-8")
    (package / "nested" / "__init__.py").write_text("raise KeyboardInterrupt\n", encoding="utf-8")
    (package / "nested" / "deep.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    from openmarkets.core.dependencies import missing_dependencies

    def plugin(*requires):
        return ProviderPlugin(name="dotted", description="Test provider", requires=requires)

    located = ("exits_on_import", "exits_on_import.client", "exits_on_import.nested", "exits_on_import.nested.deep")
    assert missing_dependencies(plugin(*located)) == ()
    absent = ("exits_on_import.absent", "exits_on_import.client.child", "exits_on_import.nested.absent", "json.absent")
    assert missing_dependencies(plugin(*absent)) == absent
    assert missing_dependencies(plugin("json.decoder", "curl_cffi.requests")) == ()
    assert "exits_on_import" not in sys.modules


def test_a_runtimes_catalog_is_the_registry_its_services_consult():
    """A tool known only to the catalog's registry is routed; the process registry is not asked."""
    charts = ProviderPlugin(
        name="charts",
        description="Test provider",
        services=(ServiceContribution("charts", "charts.s:Service", tools=("get_chart",), port=PRICE_HISTORY_PORT),),
    )
    registry = Registry([*get_registry().providers.values(), charts], third_party=["charts"])
    assert get_registry().routed_port("get_chart") is None
    runtime = ProviderRuntime(catalog=resolve_catalog(providers="charts,wsj", registry=registry))
    try:
        assert PriceHistoryService(runtime=runtime).resolve_source("get_chart", None) == "wsj"
        with pytest.raises(ValueError, match="get_chart is not a multi-source tool"):
            PriceHistoryService().resolve_source("get_chart", None)
    finally:
        runtime.close()
    with pytest.raises(ValueError, match="Runtime providers must be a nonempty supported selection: Invalid providers"):
        ProviderRuntime(providers=frozenset({"charts"}))


def test_a_source_must_implement_every_operation_of_its_port(fake):
    assert isinstance(open_source(PRICE_HISTORY_PORT, "fake"), fake)
    with pytest.raises(ProviderContractError, match="does not implement market_indices: missing get_volatility_vix"):
        open_source(MARKET_INDICES_PORT, "fake")
    with pytest.raises(ProviderContractError, match="missing get_volatility_vix"):
        MarketIndexService().get_global_indices(source="fake")
