"""Unit tests for SEC EDGAR core client layer."""

import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest

from openmarkets.core.exceptions import DataUnavailableError, InvalidSymbolError, ProviderContractError
from openmarkets.providers.sec.client import (
    build_sec_doc_url,
    fetch_sec_company_facts,
    fetch_sec_concept,
    fetch_sec_submissions,
    resolve_cik,
    search_sec_entities,
)


@pytest.fixture(autouse=True)
def isolated_sec_catalog(monkeypatch):
    """Catalog cache contents must not make lookup tests depend on worker order."""
    monkeypatch.setattr("openmarkets.providers.sec.client._CIK_CACHE", None)


def test_build_sec_doc_url():
    url = build_sec_doc_url("0000320193", "0000320193-26-000020", "aapl-20260627.htm")
    assert url == "https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl-20260627.htm"


def test_resolve_cik_pure_digits():
    cik, title = resolve_cik("320193")
    assert cik == "0000320193"
    assert "320193" in title


def test_resolve_cik_ticker():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft Corp"},
    }
    mock_session.get.return_value = mock_resp

    cik, title = resolve_cik("AAPL", session=mock_session)
    assert cik == "0000320193"
    assert title == "Apple Inc."


def test_resolve_cik_invalid():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
    mock_session.get.return_value = mock_resp

    with pytest.raises(InvalidSymbolError):
        resolve_cik("COMPLETELY_INVALID_TICKER_XYZ", session=mock_session)


def test_fetch_sec_submissions():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"name": "Apple Inc.", "sic": "3571"}
    mock_session.get.return_value = mock_resp

    data = fetch_sec_submissions("0000320193", session=mock_session)
    assert data["name"] == "Apple Inc."
    assert data["sic"] == "3571"


def test_fetch_sec_submissions_404():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 404
    mock_session.get.return_value = mock_resp

    with pytest.raises(DataUnavailableError):
        fetch_sec_submissions("0000000000", session=mock_session)


def test_fetch_sec_company_facts():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"entityName": "Apple Inc.", "facts": {"us-gaap": {}}}
    mock_session.get.return_value = mock_resp

    data = fetch_sec_company_facts("0000320193", session=mock_session)
    assert data["entityName"] == "Apple Inc."


def test_fetch_sec_concept():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"label": "Revenues", "units": {"USD": []}}
    mock_session.get.return_value = mock_resp

    data = fetch_sec_concept("0000320193", concept="Revenues", session=mock_session)
    assert data["label"] == "Revenues"


def test_search_sec_entities():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft Corp"},
    }
    mock_session.get.return_value = mock_resp

    res = search_sec_entities("Apple", limit=5, session=mock_session)
    assert len(res) >= 1
    assert res[0]["ticker"] == "AAPL"


def test_search_results_cannot_mutate_cached_ticker_resolution():
    session = MagicMock()
    session.get.return_value.json.return_value = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
    matches = search_sec_entities("AAPL", session=session)
    matches[0]["cik"] = "0000000001"
    matches[0]["title"] = "Caller-owned change"
    matches.clear()

    assert resolve_cik("AAPL", session=session) == ("0000320193", "Apple Inc.")
    assert search_sec_entities("Apple", session=session)[0]["cik"] == "0000320193"
    session.get.assert_called_once()


@pytest.mark.parametrize("query", ["", "  "])
def test_empty_search_does_not_load_the_catalog(query):
    session = MagicMock()
    with pytest.raises(ValueError, match="query must not be empty"):
        search_sec_entities(query, session=session)
    session.get.assert_not_called()


@pytest.mark.parametrize(
    "bad_entry",
    [
        None,
        "invalid row",
        {"cik_str": True, "ticker": "AAPL", "title": "Apple"},
        {"cik_str": "320193", "ticker": "AAPL", "title": "Apple"},
        {"cik_str": 0, "ticker": "AAPL", "title": "Apple"},
        {"cik_str": -1, "ticker": "AAPL", "title": "Apple"},
        {"cik_str": 10_000_000_000, "ticker": "AAPL", "title": "Apple"},
        {"cik_str": 320193, "ticker": None, "title": "Apple"},
        {"cik_str": 320193, "ticker": " ", "title": "Apple"},
        {"cik_str": 320193, "ticker": "AAPL", "title": None},
        {"cik_str": 320193, "ticker": "AAPL", "title": " "},
    ],
)
def test_malformed_catalog_does_not_publish_a_partial_cache(bad_entry):
    session = MagicMock()
    valid = {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}
    session.get.return_value.json.side_effect = [{"0": valid, "1": bad_entry}, {"0": valid}]

    with pytest.raises(ProviderContractError, match="SEC ticker catalog entry"):
        resolve_cik("AAPL", session=session)
    assert resolve_cik("AAPL", session=session) == ("0000320193", "Apple Inc.")
    assert session.get.call_count == 2


@pytest.fixture
def catalog_clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("openmarkets.providers.sec.client.time.monotonic", lambda: now[0])
    return now


def test_expired_catalog_updates_existing_entries_and_discovers_new_tickers(catalog_clock):
    session = MagicMock()
    session.get.return_value.json.side_effect = [
        {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}},
        {
            "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
            "1": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft"},
        },
    ]
    assert resolve_cik("AAPL", session=session) == ("0000320193", "Apple")
    catalog_clock[0] = 3599
    with pytest.raises(InvalidSymbolError):
        resolve_cik("MSFT", session=session)
    session.get.assert_called_once()

    catalog_clock[0] = 3600
    assert resolve_cik("MSFT", session=session) == ("0000789019", "Microsoft")
    assert resolve_cik("AAPL", session=session) == ("0000320193", "Apple Inc.")
    assert session.get.call_count == 2


def test_refresh_replaces_the_catalog_instead_of_retaining_removed_tickers(catalog_clock):
    session = MagicMock()
    session.get.return_value.json.side_effect = [
        {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}},
        {"0": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft"}},
    ]
    resolve_cik("AAPL", session=session)
    catalog_clock[0] = 3600
    with pytest.raises(InvalidSymbolError):
        resolve_cik("AAPL", session=session)
    assert resolve_cik("MSFT", session=session) == ("0000789019", "Microsoft")
    assert session.get.call_count == 2


def test_failed_refresh_is_reported_and_the_next_lookup_can_retry(catalog_clock):
    session = MagicMock()
    valid = {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}
    session.get.return_value.json.side_effect = [{"0": valid}, {"0": None}, {"0": valid}]
    resolve_cik("AAPL", session=session)
    catalog_clock[0] = 3600
    with pytest.raises(ProviderContractError):
        resolve_cik("AAPL", session=session)
    assert resolve_cik("AAPL", session=session) == ("0000320193", "Apple")
    assert session.get.call_count == 3


def test_concurrent_lookups_share_one_catalog_refresh(catalog_clock):
    session = MagicMock()
    response = session.get.return_value
    response.json.return_value = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}}
    resolve_cik("AAPL", session=session)
    catalog_clock[0] = 3600
    entered, release = threading.Event(), threading.Event()

    def fetch(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=5)
        return response

    session.get.side_effect = fetch
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(resolve_cik, "AAPL", session) for _ in range(8)]
        try:
            assert entered.wait(timeout=2)
            assert session.get.call_count == 2  # initial load and one active refresh
        finally:
            release.set()
        assert [future.result(timeout=2) for future in futures] == [("0000320193", "Apple")] * 8
    assert session.get.call_count == 2
