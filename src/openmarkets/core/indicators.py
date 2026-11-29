"""Source-independent indicators over ordered closes, without resampling or filling.

EMA uses an SMA seed then alpha=2/(window+1). RSI uses Wilder smoothing with
an SMA seed of window price changes; a flat window has RSI 50. Bollinger bands
use population standard deviation. MACD signals use SMA-seeded EMA as well.
"""

import math
import sys
from collections.abc import Callable, Sequence
from statistics import fmean, pstdev
from typing import TypeVar


def _validate(prices: Sequence[float | None], window: int) -> None:
    if window < 1:
        raise ValueError("Window must be positive")
    if any(not math.isfinite(value) for value in prices if value is not None):
        raise ValueError("Indicator prices must be finite")


_T = TypeVar("_T")


def _segments(prices: Sequence[float | None], calculate: Callable[[list[float]], list[_T | None]]) -> list[_T | None]:
    """Restart indicator warm-up after a missing provider observation."""
    result: list[_T | None] = [None] * len(prices)
    segment: list[float] = []
    start = 0
    for index, price in enumerate([*prices, None]):
        if price is None:
            if segment:
                result[start:index] = calculate(segment)
            segment = []
            start = index + 1
        else:
            segment.append(price)
    return result


def sma(prices: Sequence[float | None], window: int) -> list[float | None]:
    _validate(prices, window)
    if None in prices:
        return _segments(prices, lambda values: sma(values, window))
    prices = [value for value in prices if value is not None]
    return [fmean(prices[i - window + 1 : i + 1]) if i >= window - 1 else None for i in range(len(prices))]


def ema(prices: Sequence[float | None], window: int) -> list[float | None]:
    _validate(prices, window)
    if None in prices:
        return _segments(prices, lambda values: ema(values, window))
    prices = [value for value in prices if value is not None]
    result: list[float | None] = [None] * len(prices)
    if len(prices) < window:
        return result
    current = fmean(prices[:window])
    result[window - 1] = current
    alpha = 2.0 / (window + 1)
    for i in range(window, len(prices)):
        current = alpha * prices[i] + (1 - alpha) * current
        result[i] = current
    return result


def rsi(prices: Sequence[float | None], window: int) -> list[float | None]:
    _validate(prices, window)
    if window < 2:
        raise ValueError("RSI window must be at least 2")
    if None in prices:
        return _segments(prices, lambda values: rsi(values, window))
    prices = [value for value in prices if value is not None]
    result: list[float | None] = [None] * len(prices)
    if len(prices) <= window:
        return result
    changes = [b - a for a, b in zip(prices, prices[1:], strict=False)]
    gain = fmean(max(change, 0) for change in changes[:window])
    loss = fmean(max(-change, 0) for change in changes[:window])
    for i in range(window, len(prices)):
        if i > window:
            gain = (gain * (window - 1) + max(changes[i - 1], 0)) / window
            loss = (loss * (window - 1) + max(-changes[i - 1], 0)) / window
        result[i] = 50.0 if gain == loss == 0 else (100.0 if loss == 0 else 100 - 100 / (1 + gain / loss))
    return result


def macd(prices: Sequence[float | None], fast: int, slow: int, signal: int) -> list[tuple[float, float, float] | None]:
    if fast < 1 or slow <= fast or signal < 1:
        raise ValueError("MACD requires 0 < fast < slow and a positive signal window")
    if None in prices:
        return _segments(prices, lambda values: macd(values, fast, slow, signal))
    fast_values, slow_values = ema(prices, fast), ema(prices, slow)
    values = [a - b for a, b in zip(fast_values, slow_values, strict=True) if a is not None and b is not None]
    signals = ema(values, signal)
    result: list[tuple[float, float, float] | None] = [None] * len(prices)
    for offset, (value, signal_value) in enumerate(zip(values, signals, strict=True), start=slow - 1):
        if signal_value is not None:
            result[offset] = (value, signal_value, value - signal_value)
    return result


def _population_stdev(values: Sequence[float], mean: float) -> float:
    """Use corrected two-pass variance, with exact arithmetic at float extremes."""
    if all(value == values[0] for value in values):
        return 0.0
    try:
        deviations = [value - mean for value in values]
        squared = math.fsum(value * value for value in deviations)
        # The supplied mean may be rounded; subtract its contribution to variance.
        correction = math.fsum(deviations) ** 2 / len(values)
        variance = (squared - correction) / len(values)
        if math.isfinite(variance) and variance >= sys.float_info.min:
            return math.sqrt(variance)
    except OverflowError:
        pass
    # Squaring can overflow or underflow even when standard deviation is finite.
    return pstdev(values)


def bollinger(
    prices: Sequence[float | None], window: int, multiplier: float
) -> list[tuple[float, float, float] | None]:
    _validate(prices, window)
    if not math.isfinite(multiplier) or multiplier <= 0:
        raise ValueError("Bollinger multiplier must be finite and positive")
    if None in prices:
        return _segments(prices, lambda values: bollinger(values, window, multiplier))
    prices = [value for value in prices if value is not None]
    result: list[tuple[float, float, float] | None] = []
    for i, mean in enumerate(sma(prices, window)):
        if mean is None:
            result.append(None)
        else:
            width = multiplier * _population_stdev(prices[i - window + 1 : i + 1], mean)
            result.append((mean - width, mean, mean + width))
    return result
