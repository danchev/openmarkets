"""Fertilizer observations preserve source meaning and reject malformed data."""

from unittest.mock import Mock

import pytest

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError, ProviderUnavailableError
from openmarkets.providers.greenmarkets.repository import FERTILIZER_URL, GreenMarketsRepository


@pytest.fixture
def transport():
    session = Mock()
    session.get.return_value.json.return_value = [{"data": [[1616457600000, 750.25], [1617062400000, 755.50]]}]
    return session


def test_latest_observation_is_selected_by_date_not_delivery_order(transport):
    transport.get.return_value.json.return_value = {"data": [[1617062400000, 755.50], [1616457600000, 750.25]]}
    result = GreenMarketsRepository(session=transport).get_fertilizer_index()
    assert result.source == "greenmarkets"
    assert result.latest_date == "2021-03-30"
    assert result.latest_price == 755.50
    assert [point.timestamp for point in result.data_points] == [1616457600000, 1617062400000]
    # No per-request override may defeat the configured/borrowed session timeout.
    transport.get.assert_called_once_with(FERTILIZER_URL)


def test_null_prices_are_absence_and_zero_is_a_valid_observation(transport):
    transport.get.return_value.json.return_value = [{"data": [[1616457600000, 0], [1617062400000, None]]}]
    result = GreenMarketsRepository(session=transport).get_fertilizer_index()
    assert len(result.data_points) == 1
    assert result.latest_price == 0
    assert result.latest_date == "2021-03-23"


@pytest.mark.parametrize("price", [True, "750.25", float("nan"), float("inf"), float("-inf")])
def test_invalid_prices_are_not_coerced_or_reported_as_data(transport, price):
    transport.get.return_value.json.return_value = [{"data": [[1616457600000, price]]}]
    with pytest.raises(ProviderContractError, match="Green Markets"):
        GreenMarketsRepository(session=transport).get_fertilizer_index()


@pytest.mark.parametrize("timestamp", [True, "1616457600000", 1616457600000.5, float("nan"), float("inf"), 10**1000])
def test_invalid_timestamps_cannot_fabricate_observation_dates(transport, timestamp):
    transport.get.return_value.json.return_value = [{"data": [[timestamp, 750.25]]}]
    with pytest.raises(ProviderContractError, match="Green Markets"):
        GreenMarketsRepository(session=transport).get_fertilizer_index()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"data": None},
        {"data": "bad"},
        [{"data": []}, {"data": []}],
        {"data": [None]},
        {"data": [[1616457600000]]},
        {"data": [[1616457600000, 750.25], [1616457600000, 750.25]]},
    ],
)
def test_malformed_data_is_not_silently_skipped(transport, payload):
    transport.get.return_value.json.return_value = payload
    with pytest.raises(ProviderContractError):
        GreenMarketsRepository(session=transport).get_fertilizer_index()


@pytest.mark.parametrize("payload", [[], {"data": []}, [{"data": [[1616457600000, None]]}]])
def test_valid_empty_results_are_unavailable_not_malformed(transport, payload):
    transport.get.return_value.json.return_value = payload
    with pytest.raises(DataUnavailableError):
        GreenMarketsRepository(session=transport).get_fertilizer_index()


def test_transport_failures_preserve_their_classification(transport):
    transport.get.side_effect = TimeoutError("transport timed out")
    with pytest.raises(ProviderUnavailableError, match="transport timed out"):
        GreenMarketsRepository(session=transport).get_fertilizer_index()
