"""Normalized WSJ history preserves timestamps, volume and missing observations."""

from unittest.mock import Mock

import pytest

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.providers.wsj.repositories.history import WSJHistoryRepository


def test_wsj_normalized_history_and_request_options(monkeypatch):
    fetch = Mock(
        return_value={
            "TimeInfo": {"Ticks": [1616457600000, 1616544000000]},
            "Series": [
                {"SeriesId": "s1", "DataPoints": [[150, 155, 149, 153.5], [153.5, 158, 152, 157.2]]},
                {"SeriesId": "i3", "DataPoints": [[1000000], [1200000]]},
            ],
        }
    )
    monkeypatch.setattr("openmarkets.providers.wsj.repositories.history.fetch_wsj_timeseries", fetch)
    history = WSJHistoryRepository().get_history("AAPL", "5d", "5m", extended_hours=True)
    assert history.source == "wsj" and history.adjustment == "wsj_native"
    assert history.extended_hours
    assert history.data_points[0].close == 153.5
    assert history.data_points[1].volume == 1200000
    assert history.data_points[0].date.isoformat() == "2021-03-23T00:00:00+00:00"
    assert fetch.call_args.kwargs["step"] == "PT5M"
    assert fetch.call_args.kwargs["timeframe"] == "D5"
    assert fetch.call_args.kwargs["extended_hours"] is True


def test_wsj_missing_closes_are_gaps_without_fabricated_prices(monkeypatch):
    monkeypatch.setattr(
        "openmarkets.providers.wsj.repositories.history.fetch_wsj_timeseries",
        lambda **kw: {
            "TimeInfo": {"Ticks": [1616457600000, 1616544000000]},
            "Series": [{"DataPoints": [[1, 2, 0, None], [2, 3, 1, 2]]}],
        },
    )
    points = WSJHistoryRepository().get_history("AAPL").data_points
    assert points[0].close is None and points[1].close == 2


@pytest.mark.parametrize("options", [{"adjusted": True}, {"period": "ytd"}, {"interval": "90m"}])
def test_wsj_unsupported_options_fail_before_io(monkeypatch, options):
    fetch = Mock(side_effect=AssertionError("Provider called for unsupported options"))
    monkeypatch.setattr("openmarkets.providers.wsj.repositories.history.fetch_wsj_timeseries", fetch)
    with pytest.raises(ValueError):
        WSJHistoryRepository().get_history("AAPL", **options)
    fetch.assert_not_called()


def test_wsj_no_valid_close_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "openmarkets.providers.wsj.repositories.history.fetch_wsj_timeseries",
        lambda **kw: {"TimeInfo": {"Ticks": [1616457600000]}, "Series": [{"DataPoints": [[1, 2, 0, None]]}]},
    )
    with pytest.raises(DataUnavailableError):
        WSJHistoryRepository().get_history("AAPL")
