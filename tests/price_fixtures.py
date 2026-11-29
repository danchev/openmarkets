"""Dated provider-shaped histories, instead of numeric-index stand-ins."""

import pandas as pd


def dated_history(data=None, **kwargs):
    frame = pd.DataFrame(data, **kwargs)
    if isinstance(frame.index, pd.RangeIndex) and not {"Date", "Datetime"}.intersection(frame.columns):
        frame.index = pd.date_range("2024-01-01", periods=len(frame), tz="UTC")
    return frame
