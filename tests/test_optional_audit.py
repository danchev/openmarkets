"""Keep the live audit from misclassifying valid cross-sectional market data."""

import runpy
from pathlib import Path

AUDIT = runpy.run_path(str(Path(__file__).parents[1] / "scripts/audit_optional_parameters.py"))


def test_repeated_dates_across_market_indices_are_not_a_history_ordering_failure():
    snapshot = {
        "indices": [
            {"symbol": "SPX", "date": "2026-11-27", "value": 100},
            {"symbol": "FTSE", "date": "2026-11-27", "value": 200},
        ]
    }
    assert list(AUDIT["observation_lists"](snapshot)) == []


def test_nested_histories_are_available_for_limit_checks_including_empty_histories():
    dated = [{"date": "2026-11-27", "value": 100}]
    accounting = [{"end": "2026-09-30", "val": 5}]
    response = {
        "nested": [{"cpi_history": dated}],
        "data_points": accounting,
        "optional_history": [],
        "history": dated,
        "history_5y": dated,
    }
    assert list(AUDIT["observation_lists"](response)) == [dated, accounting, [], dated, dated]
