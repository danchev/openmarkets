"""Unit tests for SEC EDGAR repository layer."""

from unittest.mock import patch

import pytest

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.providers.sec.repository import SECEDGARRepository
from openmarkets.schemas.sec import (
    SECCIKLookupResult,
    SECCompanyProfile,
    SECFilingItem,
    SECXBRLCompanyFactsSummary,
    SECXBRLConceptTimeseries,
)

SAMPLE_SUBMISSIONS = {
    "name": "Apple Inc.",
    "sic": "3571",
    "sicDescription": "Electronic Computers",
    "fiscalYearEnd": "0930",
    "stateOfIncorporationDescription": "California",
    "addresses": {
        "business": {
            "street1": "One Apple Park Way",
            "city": "Cupertino",
            "stateOrCountryDescription": "CA",
            "zipCode": "95014",
        }
    },
    "filings": {
        "recent": {
            "form": ["10-Q", "8-K", "4", "10-K"],
            "filingDate": ["2026-07-31", "2026-07-30", "2026-06-17", "2025-11-01"],
            "reportDate": ["2026-06-27", "2026-07-30", None, "2025-09-30"],
            "accessionNumber": [
                "0000320193-26-000020",
                "0000320193-26-000018",
                "0001140361-26-025622",
                "0000320193-25-000100",
            ],
            "primaryDocument": [
                "aapl-20260627.htm",
                "aapl-20260730.htm",
                "form4.xml",
                "aapl-20250930.htm",
            ],
            "primaryDocDescription": ["10-Q", "8-K", "FORM 4", "10-K"],
            "isXBRL": [1, 0, 0, 1],
        }
    },
}

SAMPLE_FACTS = {
    "entityName": "Apple Inc.",
    "facts": {
        "us-gaap": {
            "Revenues": {
                "label": "Revenue",
                "description": "Total revenue",
                "units": {
                    "USD": [
                        {"end": "2026-03-28", "val": 90000000000, "fy": 2026, "fp": "Q2", "form": "10-Q"},
                        {"end": "2026-06-27", "val": 95000000000, "fy": 2026, "fp": "Q3", "form": "10-Q"},
                    ]
                },
            },
            "Assets": {
                "label": "Total Assets",
                "units": {"USD": [{"end": "2026-06-27", "val": 350000000000, "fy": 2026, "fp": "Q3", "form": "10-Q"}]},
            },
        }
    },
}


def test_get_company_profile():
    repo = SECEDGARRepository()
    with patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")):
        with patch("openmarkets.providers.sec.repository.fetch_sec_submissions", return_value=SAMPLE_SUBMISSIONS):
            profile = repo.get_company_profile("AAPL")
            assert isinstance(profile, SECCompanyProfile)
            assert profile.ticker == "AAPL"
            assert profile.cik == "0000320193"
            assert profile.sic == "3571"
            assert profile.business_address is not None
            assert profile.business_address.city == "Cupertino"


def test_get_recent_filings():
    repo = SECEDGARRepository()
    with patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")):
        with patch("openmarkets.providers.sec.repository.fetch_sec_submissions", return_value=SAMPLE_SUBMISSIONS):
            filings = repo.get_recent_filings("AAPL", limit=10)
            assert len(filings) == 4
            assert all(isinstance(f, SECFilingItem) for f in filings)
            assert filings[0].form == "10-Q"
            assert filings[0].document_url.startswith("https://www.sec.gov/Archives/edgar/data/320193/")


def test_get_recent_filings_rejects_mismatched_required_arrays():
    recent = SAMPLE_SUBMISSIONS["filings"]["recent"]
    submissions = {"filings": {"recent": {**recent, "accessionNumber": recent["accessionNumber"][:-1]}}}
    with (
        patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")),
        patch("openmarkets.providers.sec.repository.fetch_sec_submissions", return_value=submissions),
        pytest.raises(ProviderContractError, match="SEC recent filings arrays have inconsistent lengths"),
    ):
        SECEDGARRepository().get_recent_filings("AAPL", limit=1)


def test_get_filtered_filings():
    repo = SECEDGARRepository()
    with patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")):
        with patch("openmarkets.providers.sec.repository.fetch_sec_submissions", return_value=SAMPLE_SUBMISSIONS):
            ten_k = repo.get_10k_annual_filings("AAPL", limit=5)
            assert len(ten_k) == 1
            assert ten_k[0].form == "10-K"

            ten_q = repo.get_10q_quarterly_filings("AAPL", limit=5)
            assert len(ten_q) == 1
            assert ten_q[0].form == "10-Q"

            eight_k = repo.get_8k_material_events("AAPL", limit=5)
            assert len(eight_k) == 1
            assert eight_k[0].form == "8-K"

            form4 = repo.get_insider_form4_filings("AAPL", limit=5)
            assert len(form4) == 1
            assert form4[0].form == "4"


def test_get_xbrl_facts_summary():
    repo = SECEDGARRepository()
    with patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")):
        with patch("openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value=SAMPLE_FACTS):
            summary = repo.get_xbrl_facts_summary("AAPL")
            assert isinstance(summary, SECXBRLCompanyFactsSummary)
            assert summary.available_gaap_concepts_count == 2
            assert "REVENUES" in summary.key_metrics_available
            assert "ASSETS" in summary.key_metrics_available


def test_get_xbrl_concept_timeseries():
    repo = SECEDGARRepository()
    with patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")):
        with patch("openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value=SAMPLE_FACTS):
            series = repo.get_xbrl_concept_timeseries("AAPL", concept="REVENUES", limit=10)
            assert isinstance(series, SECXBRLConceptTimeseries)
            assert series.concept == "Revenues"
            assert series.latest_value == 95000000000
            assert len(series.observations) == 2


def test_xbrl_exact_revenues_tag_is_distinct_from_alias():
    preferred_tag = "RevenueFromContractWithCustomerExcludingAssessedTax"
    gaap = SAMPLE_FACTS["facts"]["us-gaap"]
    facts = {"facts": {"us-gaap": {**gaap, preferred_tag: gaap["Revenues"]}}}
    with (
        patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")),
        patch("openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value=facts),
    ):
        repo = SECEDGARRepository()
        assert repo.get_xbrl_concept_timeseries("AAPL", concept="Revenues").concept == "Revenues"
        assert repo.get_xbrl_concept_timeseries("AAPL", concept="REVENUES").concept == preferred_tag
        assert repo.get_xbrl_concept_timeseries("AAPL", concept="revenues").concept == preferred_tag


def test_xbrl_legacy_space_separated_alias():
    facts = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"USD": [{"end": "2026-01-01", "val": 5}]}}}}}
    with (
        patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")),
        patch("openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value=facts),
    ):
        repo = SECEDGARRepository()
        assert repo.get_xbrl_concept_timeseries("AAPL", "net income").concept == "NetIncomeLoss"
        assert repo.get_xbrl_concept_timeseries("AAPL", "net_income").concept == "NetIncomeLoss"


@pytest.mark.parametrize("bad_period", ["2022-01-01", "2027-01-01", "unknown"])
def test_xbrl_alias_only_decodes_values_for_the_selected_tag(bad_period):
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [{"end": "2026-01-01", "val": 100}]}},
                "SalesRevenueNet": {"units": {"USD": [{"end": bad_period, "val": "malformed"}]}},
            }
        }
    }
    with (
        patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")),
        patch("openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value=facts),
    ):
        repo = SECEDGARRepository()
        if bad_period == "2022-01-01":
            assert repo.get_xbrl_concept_timeseries("AAPL", "REVENUES").latest_value == 100
        else:
            with pytest.raises(ProviderContractError):
                repo.get_xbrl_concept_timeseries("AAPL", "REVENUES")
        with pytest.raises(ProviderContractError):
            repo.get_xbrl_concept_timeseries("AAPL", "SalesRevenueNet")


def test_xbrl_alias_prefers_latest_period_over_recent_refiling():
    preferred_tag = "RevenueFromContractWithCustomerExcludingAssessedTax"
    facts = {
        "facts": {
            "us-gaap": {
                preferred_tag: {"units": {"USD": [{"end": "2022-01-30", "filed": "2026-10-01", "val": 10}]}},
                "Revenues": {"units": {"USD": [{"end": "2026-07-26", "filed": "2026-08-01", "val": 20}]}},
            }
        }
    }
    with (
        patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0001045810", "NVIDIA Corp")),
        patch("openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value=facts),
    ):
        repo = SECEDGARRepository()
        resolved = repo.get_xbrl_concept_timeseries("NVDA", concept="REVENUES", limit=1)
        assert (resolved.concept, resolved.latest_period, resolved.latest_value) == ("Revenues", "2026-07-26", 20)
        exact = repo.get_xbrl_concept_timeseries("NVDA", concept=preferred_tag, limit=1)
        assert (exact.concept, exact.latest_period, exact.latest_value) == (preferred_tag, "2022-01-30", 10)


def test_xbrl_aliases_exclude_newer_component_tags():
    gaap = {
        tag: {"units": {"USD": [{"end": period, "val": value}]}}
        for tag, period, value in (
            ("StockholdersEquity", "2025-01-01", 100),
            ("CommonStockValue", "2026-01-01", 1),
            ("Revenues", "2025-01-01", 300),
            ("InterestAndDividendIncomeOperating", "2026-01-01", 2),
        )
    }
    with (
        patch("openmarkets.providers.sec.repository.resolve_cik", return_value=("0000320193", "Apple Inc.")),
        patch(
            "openmarkets.providers.sec.repository.fetch_sec_company_facts", return_value={"facts": {"us-gaap": gaap}}
        ),
    ):
        repo = SECEDGARRepository()
        for alias, expected, component in (
            ("STOCKHOLDERS_EQUITY", "StockholdersEquity", "CommonStockValue"),
            ("REVENUES", "Revenues", "InterestAndDividendIncomeOperating"),
        ):
            assert repo.get_xbrl_concept_timeseries("AAPL", alias).concept == expected
            assert repo.get_xbrl_concept_timeseries("AAPL", component).concept == component


def test_search_cik():
    repo = SECEDGARRepository()
    with patch(
        "openmarkets.providers.sec.repository.search_sec_entities",
        return_value=[{"ticker": "AAPL", "cik": "0000320193", "title": "Apple Inc."}],
    ):
        results = repo.search_cik("Apple")
        assert len(results) == 1
        assert isinstance(results[0], SECCIKLookupResult)
        assert results[0].ticker == "AAPL"
