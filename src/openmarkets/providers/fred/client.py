"""Core client utilities for Federal Reserve Economic Data (FRED).

Fetches public macroeconomic timeseries data from the Federal Reserve Bank of St. Louis
without requiring mandatory API keys.
"""

import csv
import math
from datetime import date
from io import StringIO
from typing import Any

from curl_cffi.requests import Session

from openmarkets.core.exceptions import APIError, DataUnavailableError, ProviderContractError, ProviderUnavailableError
from openmarkets.core.http import get_session
from openmarkets.core.provider import provider_operation

# Catalog of primary macroeconomic series metadata
FRED_SERIES_CATALOG: dict[str, dict[str, str]] = {
    "CPIAUCSL": {
        "title": "Consumer Price Index for All Urban Consumers: All Items",
        "units": "Index 1982-1984=100",
        "frequency": "Monthly",
    },
    "CPILFESL": {
        "title": "Core CPI (All Items Less Food and Energy)",
        "units": "Index 1982-1984=100",
        "frequency": "Monthly",
    },
    "PCEPILFE": {
        "title": "Core PCE Price Index (Excluding Food and Energy)",
        "units": "Index 2017=100",
        "frequency": "Monthly",
    },
    "FEDFUNDS": {
        "title": "Effective Federal Funds Rate",
        "units": "Percent",
        "frequency": "Monthly",
    },
    "DFF": {
        "title": "Daily Effective Federal Funds Rate",
        "units": "Percent",
        "frequency": "Daily",
    },
    "SOFR": {
        "title": "Secured Overnight Financing Rate",
        "units": "Percent",
        "frequency": "Daily",
    },
    "UNRATE": {
        "title": "Civilian Unemployment Rate",
        "units": "Percent",
        "frequency": "Monthly",
    },
    "PAYEMS": {
        "title": "All Employees, Total Nonfarm Payrolls",
        "units": "Thousands of Persons",
        "frequency": "Monthly",
    },
    "GDPC1": {
        "title": "Real Gross Domestic Product",
        "units": "Billions of Chained 2017 Dollars",
        "frequency": "Quarterly",
    },
    "GDP": {
        "title": "Gross Domestic Product (Nominal)",
        "units": "Billions of Dollars",
        "frequency": "Quarterly",
    },
    "M2SL": {
        "title": "M2 Money Supply",
        "units": "Billions of Dollars",
        "frequency": "Monthly",
    },
    "WALCL": {
        "title": "Federal Reserve Total Assets (Balance Sheet)",
        "units": "Millions of Dollars",
        "frequency": "Weekly",
    },
    "T10YIE": {
        "title": "10-Year Breakeven Inflation Rate",
        "units": "Percent",
        "frequency": "Daily",
    },
    "T5YIE": {
        "title": "5-Year Breakeven Inflation Rate",
        "units": "Percent",
        "frequency": "Daily",
    },
    "T10Y2Y": {
        "title": "10-Year Treasury Minus 2-Year Treasury Yield Spread",
        "units": "Percent",
        "frequency": "Daily",
    },
    "STLFSI4": {
        "title": "St. Louis Fed Financial Stress Index",
        "units": "Index",
        "frequency": "Weekly",
    },
    "BAMLH0A0HYM2": {
        "title": "ICE BofA US High Yield Index Option-Adjusted Spread",
        "units": "Percent",
        "frequency": "Daily",
    },
}

_FRED_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


@provider_operation
def fetch_fred_timeseries(
    series_id: str,
    session: "Session | None" = None,
    timeout: float | None = None,
) -> list[dict[str, Any]]:
    """Fetch timeseries data for a given FRED series ID.

    Args:
        series_id: The FRED series identifier (e.g. 'CPIAUCSL', 'FEDFUNDS').
        session: Optional curl_cffi Session instance.
        timeout: Optional override; otherwise the owned session timeout applies.

    Returns:
        List of dicts with 'date' (YYYY-MM-DD) and 'value' (float).

    Raises:
        DataUnavailableError: A valid response contains no observations.
        ProviderContractError: The upstream CSV is malformed.
        ProviderUnavailableError: A transport or temporary upstream failure occurs.
    """
    series_key = series_id.strip().upper()
    if not series_key or not all(character.isalnum() or character == "_" for character in series_key):
        raise ValueError("series_id must contain only letters, digits, and underscores")
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be finite and positive")
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_key}"
    sess = session if session is not None else get_session()
    resp = (
        sess.get(url, headers=_FRED_HEADERS)
        if timeout is None
        else sess.get(url, headers=_FRED_HEADERS, timeout=timeout)
    )
    if resp.status_code == 404:
        raise DataUnavailableError(f"FRED endpoint returned HTTP 404 for series '{series_key}'")
    if resp.status_code == 429 or resp.status_code >= 500:
        raise ProviderUnavailableError(f"FRED endpoint returned HTTP {resp.status_code} for series '{series_key}'")
    if resp.status_code != 200:
        raise APIError(f"FRED endpoint returned HTTP {resp.status_code} for series '{series_key}'")
    if not isinstance(resp.text, str):
        raise ProviderContractError("FRED response must be CSV text")
    reader = csv.reader(StringIO(resp.text))
    header = next(reader, [])
    if (
        len(header) != 2
        or header[0].strip().lower() not in ("observation_date", "date")
        or header[1].strip() != series_key
    ):
        raise ProviderContractError(f"Invalid FRED CSV header for '{series_key}'")
    results: list[dict[str, Any]] = []
    for row in reader:
        if not row:
            continue
        if len(row) != 2:
            raise ProviderContractError(f"Malformed FRED observation for '{series_key}'")
        date_str, val_str = (part.strip() for part in row)
        if val_str in (".", "", "ND", "null"):
            continue
        try:
            observation_date = date.fromisoformat(date_str)
            value = float(val_str)
        except ValueError as exc:
            raise ProviderContractError(f"Invalid FRED observation for '{series_key}'") from exc
        if not math.isfinite(value):
            raise ProviderContractError(f"Non-finite FRED observation for '{series_key}'")
        results.append({"date": observation_date.isoformat(), "value": value})
    if not results:
        raise DataUnavailableError(f"No observations available for FRED series '{series_key}'")
    return results
