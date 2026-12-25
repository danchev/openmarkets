"""Malformed SEC containers and observations must not become successful absence."""

from unittest.mock import Mock

import pytest

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.providers.sec.repository import SECEDGARRepository


@pytest.fixture
def sec(monkeypatch):
    monkeypatch.setattr("openmarkets.providers.sec.repository.resolve_cik", lambda *a, **kw: ("0000320193", "Apple"))
    facts, fallback = Mock(), Mock()
    monkeypatch.setattr("openmarkets.providers.sec.repository.fetch_sec_company_facts", facts)
    monkeypatch.setattr("openmarkets.providers.sec.repository.fetch_sec_concept", fallback)
    return SECEDGARRepository(session=Mock()), facts, fallback


@pytest.mark.parametrize("payload", [None, [], {}, {"facts": None}, {"facts": []}, {"facts": {"us-gaap": []}}])
@pytest.mark.parametrize("operation", ["get_xbrl_facts_summary", "get_xbrl_concept_timeseries"])
def test_invalid_taxonomy_containers_fail_at_the_boundary(sec, payload, operation):
    repository, facts, fallback = sec
    facts.return_value = payload
    with pytest.raises(ProviderContractError, match="SEC company facts"):
        getattr(repository, operation)("AAPL")
    fallback.assert_not_called()


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize(
    "concept",
    [
        None,
        {},
        {"units": None},
        {"units": []},
        {"units": {"USD": None}},
        {"units": {"USD": [None]}},
        {"units": {"USD": [{"end": "2024-12-31"}]}},
        {"units": {"USD": [{"val": 10}]}},
        {"units": {"USD": [{"end": "2024-12-31", "val": None}]}},
    ],
)
def test_invalid_concept_or_observation_is_not_skipped_or_replaced_by_fallback(sec, concept, direct):
    repository, facts, fallback = sec
    facts.return_value = {"facts": {}} if direct else {"facts": {"us-gaap": {"Revenues": concept}}}
    fallback.return_value = concept
    with pytest.raises(ProviderContractError, match="SEC concept observations"):
        repository.get_xbrl_concept_timeseries("AAPL")
    assert fallback.call_count == int(direct)


@pytest.mark.parametrize("units", [{}, {"USD": []}])
def test_valid_empty_unit_series_remain_empty(sec, units):
    repository, facts, fallback = sec
    facts.return_value = {"facts": {"us-gaap": {"Revenues": {"units": units}}}}
    result = repository.get_xbrl_concept_timeseries("AAPL")
    assert result.latest_value is None
    assert result.observations == []
    fallback.assert_not_called()


def test_zero_values_and_secondary_units_are_preserved(sec):
    repository, facts, _ = sec
    facts.return_value = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "shares": [{"end": "2024-12-31", "val": 20}],
                        "USD": [{"end": "2024-12-31", "val": 0}],
                    }
                }
            }
        }
    }
    result = repository.get_xbrl_concept_timeseries("AAPL")
    assert result.unit == "USD"
    assert result.latest_value == 0
    assert len(result.observations) == 1
