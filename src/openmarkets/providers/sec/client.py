"""SEC EDGAR client layer for direct regulatory filings and XBRL ingestion.

Communicates directly with the US Securities and Exchange Commission (SEC) EDGAR
public REST APIs (data.sec.gov and www.sec.gov) using compliant User-Agent headers
and automatic CIK resolution across 10,000+ public registrants.
"""

import threading
import time
from collections.abc import Mapping
from typing import Any

from curl_cffi.requests import Session
from pydantic import BaseModel, ConfigDict, Field

from openmarkets.core.exceptions import DataUnavailableError, InvalidSymbolError
from openmarkets.core.http import get_session, retry_with_backoff
from openmarkets.core.provider import decode_model, provider_operation, require_mapping
from openmarkets.schemas.common import ISOCalendarDate
from openmarkets.schemas.sec import SECXBRLFactObservation


class _CompanyFactsPayload(BaseModel):
    facts: dict[str, dict[str, Any]]


class _TickerCatalogEntry(BaseModel):
    """One SEC catalog record, before normalization or caching."""

    model_config = ConfigDict(str_strip_whitespace=True)

    cik_str: int = Field(strict=True, gt=0, le=9_999_999_999)
    ticker: str = Field(min_length=1)
    title: str = Field(min_length=1)


class SECConceptData(BaseModel):
    """Validated SEC concept metadata and observations, grouped by reported unit."""

    label: str | None = None
    description: str | None = None
    units: dict[str, list[SECXBRLFactObservation]]


class _SECConceptPeriod(BaseModel):
    end: ISOCalendarDate


class _SECConceptPeriods(BaseModel):
    units: dict[str, list[_SECConceptPeriod]]


def sec_concept_unit(units: Mapping[str, object]) -> str:
    """Prefer USD and otherwise preserve the provider's first reported unit."""
    return "USD" if "USD" in units else next(iter(units), "USD")


def latest_sec_concept_period(payload: Any) -> str:
    """Validate the dates needed to rank a tag without decoding its values."""
    periods = decode_model(_SECConceptPeriods, payload, "SEC concept periods").units
    return max((fact.end for fact in periods.get(sec_concept_unit(periods), [])), default="")


def decode_sec_gaap_facts(payload: Any) -> dict[str, Any]:
    """Validate taxonomy objects before domain code selects a US-GAAP concept."""
    return decode_model(_CompanyFactsPayload, payload, "SEC company facts").facts.get("us-gaap", {})


def decode_sec_concept(payload: Any) -> SECConceptData:
    """Validate every supplied observation; empty unit collections remain valid."""
    return decode_model(SECConceptData, payload, "SEC concept observations")


DEFAULT_SEC_USER_AGENT = "OpenMarkets/1.0 (contact@openmarkets.ai)"

# Public metadata is shared across servers; no session is retained. Keep the
# catalog and its expiry together, and copy only the search results that escape.
_CIK_CACHE: tuple[dict[str, dict[str, Any]], float] | None = None
_CIK_CACHE_LOCK = threading.Lock()
_CIK_CACHE_TTL = 3600.0


def _get_sec_headers(user_agent: str = DEFAULT_SEC_USER_AGENT) -> dict[str, str]:
    """Return compliant HTTP headers required by SEC EDGAR APIs."""
    return {
        "User-Agent": user_agent,
        "Accept": "application/json, text/plain, */*",
        "Accept-Encoding": "gzip, deflate",
    }


def _load_sec_ticker_map(session: "Session | None" = None) -> dict[str, dict[str, Any]]:
    """Refresh expired metadata once; failed refreshes never become stale successes."""
    global _CIK_CACHE
    with _CIK_CACHE_LOCK:
        if _CIK_CACHE is not None and time.monotonic() < _CIK_CACHE[1]:
            return _CIK_CACHE[0]
        catalog = _fetch_sec_ticker_map(session)
        _CIK_CACHE = (catalog, time.monotonic() + _CIK_CACHE_TTL)
        return catalog


@provider_operation
@retry_with_backoff(retries=3, initial_delay=0.5)
def _fetch_sec_ticker_map(session: "Session | None" = None) -> dict[str, dict[str, Any]]:
    """Acquire and validate a whole catalog before it can replace the snapshot."""
    s = session if session is not None else get_session()
    url = "https://www.sec.gov/files/company_tickers.json"
    headers = _get_sec_headers()

    resp = s.get(url, headers=headers)
    resp.raise_for_status()
    raw_data = require_mapping(resp.json(), "SEC ticker catalog")

    # Format of company_tickers.json: {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}, ...}
    cache: dict[str, dict[str, Any]] = {}
    for raw_entry in raw_data.values():
        entry = decode_model(_TickerCatalogEntry, raw_entry, "SEC ticker catalog entry")
        ticker = entry.ticker.upper()
        cache[ticker] = {
            "cik": str(entry.cik_str).zfill(10),
            "cik_int": entry.cik_str,
            "ticker": ticker,
            "title": entry.title,
        }
    return cache


def resolve_cik(ticker_or_cik: str, session: "Session | None" = None) -> tuple[str, str]:
    """Resolve a stock ticker or CIK string into a 10-digit zero-padded CIK and company title.

    Args:
        ticker_or_cik: Stock ticker (e.g. 'AAPL', 'MSFT', 'NVDA') or raw CIK (e.g. '320193', '0000320193').
        session: Optional HTTP session.

    Returns:
        Tuple of (10_digit_cik, company_title).

    Raises:
        InvalidSymbolError: If the ticker/CIK cannot be resolved.
    """
    cleaned = str(ticker_or_cik).strip().upper()
    if not cleaned:
        raise InvalidSymbolError("Security identifier must not be empty.")

    # If it is purely numeric, pad to 10 digits directly
    if cleaned.isdigit():
        if len(cleaned) > 10:
            raise InvalidSymbolError("SEC CIK identifiers cannot exceed 10 digits.")
        cik_10 = cleaned.zfill(10)
        return cik_10, f"CIK {cik_10}"

    ticker_map = _load_sec_ticker_map(session=session)
    if cleaned in ticker_map:
        info = ticker_map[cleaned]
        return info["cik"], info["title"]

    raise InvalidSymbolError(f"Security identifier '{ticker_or_cik}' could not be resolved to an SEC EDGAR CIK.")


def build_sec_doc_url(cik: str, accession_number: str, primary_document: str) -> str:
    """Construct direct URL to an official SEC EDGAR primary filing document.

    Example:
        https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl-20260627.htm
    """
    cik_raw = str(int(cik)) if cik.isdigit() else cik
    acc_no_dashes = accession_number.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_raw}/{acc_no_dashes}/{primary_document}"


@provider_operation
@retry_with_backoff(retries=3, initial_delay=0.5)
def fetch_sec_submissions(cik: str, session: "Session | None" = None) -> dict[str, Any]:
    """Fetch complete corporate metadata and recent filings from SEC EDGAR submissions API.

    Args:
        cik: 10-digit zero-padded CIK.
        session: Optional HTTP session.

    Returns:
        JSON dictionary of company submissions, SIC, entity metadata, and recent filings.
    """
    s = session if session is not None else get_session()
    cik_10 = str(cik).zfill(10)
    url = f"https://data.sec.gov/submissions/CIK{cik_10}.json"
    headers = _get_sec_headers()

    resp = s.get(url, headers=headers)
    if resp.status_code == 404:
        raise DataUnavailableError(f"No SEC EDGAR submission data found for CIK {cik_10}.")
    resp.raise_for_status()
    return dict(require_mapping(resp.json(), "SEC response"))


@provider_operation
@retry_with_backoff(retries=3, initial_delay=0.5)
def fetch_sec_company_facts(cik: str, session: "Session | None" = None) -> dict[str, Any]:
    """Fetch structured US-GAAP XBRL disclosures and financial statement facts.

    Args:
        cik: 10-digit zero-padded CIK.
        session: Optional HTTP session.

    Returns:
        JSON dictionary containing all taxonomy concepts, units, and historical tagged values.
    """
    s = session if session is not None else get_session()
    cik_10 = str(cik).zfill(10)
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik_10}.json"
    headers = _get_sec_headers()

    resp = s.get(url, headers=headers)
    if resp.status_code == 404:
        raise DataUnavailableError(f"No SEC EDGAR XBRL company facts found for CIK {cik_10}.")
    resp.raise_for_status()
    return dict(require_mapping(resp.json(), "SEC response"))


@provider_operation
@retry_with_backoff(retries=3, initial_delay=0.5)
def fetch_sec_concept(
    cik: str, concept: str, taxonomy: str = "us-gaap", session: "Session | None" = None
) -> dict[str, Any]:
    """Fetch specific XBRL concept timeseries for an entity.

    Args:
        cik: 10-digit zero-padded CIK.
        concept: US-GAAP concept name (e.g. 'Revenues', 'Assets', 'GrossProfit').
        taxonomy: XBRL taxonomy, defaults to 'us-gaap' (or 'dei').
        session: Optional HTTP session.

    Returns:
        JSON dictionary containing concept details and observation units.
    """
    s = session if session is not None else get_session()
    cik_10 = str(cik).zfill(10)
    url = f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik_10}/{taxonomy}/{concept}.json"
    headers = _get_sec_headers()

    resp = s.get(url, headers=headers)
    if resp.status_code == 404:
        raise DataUnavailableError(f"No XBRL concept '{concept}' found for CIK {cik_10} under taxonomy '{taxonomy}'.")
    resp.raise_for_status()
    return dict(require_mapping(resp.json(), "SEC response"))


def search_sec_entities(query: str, limit: int = 10, session: "Session | None" = None) -> list[dict[str, Any]]:
    """Search registered SEC companies by ticker or company name.

    Args:
        query: Search term (e.g. 'Apple', 'NVDA', 'Microsoft').
        limit: Maximum results to return.
        session: Optional HTTP session.

    Returns:
        List of matching company dictionary records.
    """
    if limit <= 0:
        raise ValueError("limit must be greater than zero")
    q = query.strip().upper()
    if not q:
        raise ValueError("query must not be empty")
    ticker_map = _load_sec_ticker_map(session=session)

    matches: list[dict[str, Any]] = []

    # Exact ticker match first
    if q in ticker_map:
        matches.append(ticker_map[q])

    # Substring matches in ticker or title
    for ticker, info in ticker_map.items():
        if len(matches) >= limit:
            break
        if info in matches:
            continue
        if q in ticker or q in info["title"].upper():
            matches.append(info)

    # Callers own their search results; changing one must never alter resolution.
    return [info.copy() for info in matches[:limit]]
