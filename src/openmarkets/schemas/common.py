"""Shared date semantics for provider-facing result models."""

import math
from datetime import date, datetime, timezone
from typing import Annotated

from pydantic import BeforeValidator, Field


def iso_calendar_date(value: object) -> str:
    """Require a real calendar date in extended ISO YYYY-MM-DD form."""
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("Expected an ISO calendar date (YYYY-MM-DD)")
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected an ISO calendar date (YYYY-MM-DD)")
    return value


def observation_datetime(value: object) -> datetime:
    """Accept actual dates and ISO timestamps; never interpret numbers as epochs."""
    if isinstance(value, datetime):
        value.toordinal()  # Reject missing-date sentinels masquerading as datetime subclasses.
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, str):
        iso_calendar_date(value[:10])
        if len(value) > 10 and value[10] not in ("T", "t", " "):
            raise ValueError("Expected an ISO observation timestamp")
        return datetime.fromisoformat(value)
    raise ValueError("History observation dates must be real dates or ISO timestamps")


def not_a_flag(value: object) -> object:
    """Refuse booleans, including NumPy ones, where a number is reported.

    Strict validation refuses only Python's bool; ``numpy.True_`` converts to
    1.0. The dtype is inspected so that schemas need not import NumPy.
    """
    if isinstance(value, bool) or getattr(getattr(value, "dtype", None), "kind", None) == "b":
        raise ValueError("Input should be a valid number, not a boolean")
    return value


ISOCalendarDate = Annotated[str, BeforeValidator(iso_calendar_date)]
FiniteReportedNumber = Annotated[int, Field(strict=True)] | Annotated[float, Field(strict=True, allow_inf_nan=False)]


def optional_datetime(value: object) -> datetime | None:
    """Accept absence, ISO dates, and Unix seconds; numeric epochs are UTC.

    Invalid supplied values are validation failures rather than fabricated
    absence. Existing datetime objects retain their declared timezone.
    """
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, bool):
        raise ValueError("Boolean values are not dates")
    if isinstance(value, (int, float, str)):
        try:
            timestamp = float(value)
        except ValueError:
            if isinstance(value, str):
                return datetime.fromisoformat(value)
            raise
        if not math.isfinite(timestamp):
            raise ValueError("Date timestamps must be finite")
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (OverflowError, OSError) as exc:
            raise ValueError("Date timestamp is outside the supported range") from exc
    raise ValueError("Expected a date, datetime, ISO string or Unix seconds")
