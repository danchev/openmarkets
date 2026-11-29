"""Compare indicators with independent pandas calculations on live observations."""

import pandas as pd
import pytest

from openmarkets.core.runtime import ProviderRuntime
from openmarkets.repositories.history import PriceHistoryRepository
from openmarkets.repositories.indicators import TechnicalIndicatorRepository
from openmarkets.services.technical_analysis import TechnicalAnalysisService


def _seeded_average(values, window, alpha):
    if len(values) < window:
        return values.iloc[:0]
    seeded = values.iloc[window - 1 :].copy()
    seeded.iloc[0] = values.iloc[:window].mean()
    return seeded.ewm(alpha=alpha, adjust=False).mean()


def _reference_values(closes, indicator):
    frames = []
    # Each missing observation starts a fresh warm-up; never fill or bridge it.
    for _, segment in closes.groupby(closes.isna().cumsum()):
        values = segment.dropna()
        if indicator == "sma":
            frame = values.rolling(20).mean().to_frame("value")
        elif indicator == "ema":
            frame = _seeded_average(values, 20, 2 / 21).to_frame("value")
        elif indicator == "rsi":
            changes = values.diff().iloc[1:]
            gain = _seeded_average(changes.clip(lower=0), 20, 1 / 20)
            loss = _seeded_average(-changes.clip(upper=0), 20, 1 / 20)
            rsi = (100 - 100 / (1 + gain / loss)).mask((gain == 0) & (loss == 0), 50)
            frame = rsi.to_frame("value")
        elif indicator == "macd":
            line = _seeded_average(values, 5, 2 / 6) - _seeded_average(values, 10, 2 / 11)
            signal = _seeded_average(line.dropna(), 4, 2 / 5)
            frame = pd.DataFrame({"macd": line, "signal": signal, "histogram": line - signal})
        else:
            middle = values.rolling(20).mean()
            width = 2 * values.rolling(20).std(ddof=0)
            frame = pd.DataFrame({"lower_band": middle - width, "middle_band": middle, "upper_band": middle + width})
        frames.append(frame)
    return pd.concat(frames).dropna()


@pytest.mark.parametrize("source", ["yahoo", "wsj"])
def test_indicator_values_match_live_source_observations(source):
    runtime = ProviderRuntime(timeout=10, providers=frozenset({source}))
    reader = PriceHistoryRepository(runtime=runtime)
    observations = []

    class RecordingReader:
        def get_history(self, *args, **kwargs):
            history = reader.get_history(*args, **kwargs)
            observations.append(history)
            return history

    repository = TechnicalIndicatorRepository(runtime=runtime, history_reader=RecordingReader())
    service = TechnicalAnalysisService(repository=repository, runtime=runtime)
    cases = [
        ("sma", service.get_sma, {"window": 20}),
        ("ema", service.get_ema, {"window": 20}),
        ("rsi", service.get_rsi, {"window": 20}),
        ("macd", service.get_macd, {"fast_window": 5, "slow_window": 10, "signal_window": 4}),
        ("bollinger", service.get_bollinger_bands, {"window": 20, "multiplier": 2}),
    ]
    try:
        for indicator, calculate, options in cases:
            result = calculate("AAPL", period="6mo", source=source, **options)
            history = observations[-1]
            closes = pd.Series(
                [bar.close for bar in history.data_points],
                index=pd.DatetimeIndex([bar.date for bar in history.data_points]),
                dtype=float,
            )
            assert closes.index.is_unique and closes.index.is_monotonic_increasing
            expected = _reference_values(closes, indicator)
            assert result.data_points
            assert [point.date for point in result.data_points] == list(expected.index)
            assert result.source == history.source == source
            assert result.adjustment == history.adjustment
            for point, (_, row) in zip(result.data_points, expected.iterrows(), strict=True):
                assert point.price == closes.loc[point.date]
                assert [getattr(point, column) for column in expected.columns] == pytest.approx(
                    row.to_numpy(), rel=1e-10, abs=1e-10
                )
        volatility = service.get_volatility_metrics("AAPL", period="6mo", source=source, annualization_factor=365)
        history = observations[-1]
        closes = pd.Series([bar.close for bar in history.data_points], dtype=float)
        changes = closes.pct_change(fill_method=None).dropna()
        expected_daily = changes.std(ddof=1)
        assert volatility["daily_volatility"] == pytest.approx(expected_daily, rel=1e-10)
        assert volatility["annualized_volatility"] == pytest.approx(expected_daily * 365**0.5, rel=1e-10)
        assert volatility["annualization_factor"] == 365
        assert volatility["total_trading_days"] == len(changes)
    finally:
        runtime.close()
