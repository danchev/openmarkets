"""Independent numerical expectations for source-neutral technical indicators."""

import math
import random
from statistics import fmean, pstdev

import pytest

from openmarkets.core.indicators import bollinger, ema, macd, rsi, sma


def test_sma_and_sma_seeded_ema_on_linear_prices():
    assert sma([1, 2, 3, 4, 5], 3) == [None, None, 2, 3, 4]
    assert ema([1, 2, 3, 4, 5], 3) == [None, None, 2, 3, 4]
    assert ema([1, 2, 3, 10], 3)[-1] == 6  # alpha=1/2; previous EMA=2


def test_wilder_rsi_reference_example():
    prices = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    values = rsi(prices, 14)
    assert all(value is None for value in values[:14])
    assert values[14] == pytest.approx(70.464135, abs=1e-6)


def test_wilder_rsi_smoothing_after_the_initial_seed():
    # Window=3: seed gains=2/3, losses=1/3; subsequent (gain, loss)
    # averages are (4/9, 11/9), (8/27, 31/27), (43/81, 62/81).
    values = rsi([10, 11, 10, 11, 8, 7, 8], 3)
    assert values[:3] == [None, None, None]
    assert values[3:] == pytest.approx([200 / 3, 80 / 3, 800 / 39, 860 / 21])


@pytest.mark.parametrize("prices,expected", [([1, 2, 3, 4], 100), ([4, 3, 2, 1], 0), ([4, 4, 4, 4], 50)])
def test_rsi_zero_gain_and_loss_cases(prices, expected):
    assert rsi(prices, 2)[-1] == expected


def test_macd_linear_series_has_constant_spread_and_zero_histogram():
    values = macd(list(range(1, 10)), 2, 3, 2)
    assert values[:3] == [None, None, None]
    assert all(value == pytest.approx((0.5, 0.5, 0)) for value in values[3:])


def test_bollinger_uses_population_standard_deviation():
    bands = bollinger([1, 2, 3], 3, 2)
    assert bands[:2] == [None, None]
    assert bands[-1] == pytest.approx((2 - 2 * math.sqrt(2 / 3), 2, 2 + 2 * math.sqrt(2 / 3)))


def test_bollinger_corrects_for_a_rounded_mean():
    # The exact mean is 1e16+1, which rounds to 1e16; population deviation is 1.
    assert bollinger([1e16, 1e16 + 2], 2, 10) == [None, (1e16 - 10, 1e16, 1e16 + 10)]


@pytest.mark.parametrize(
    "prices,multiplier",
    [
        ([4.0] * 25, 2),
        ([1e-200, 2e-200, 3e-200], 2),
        ([1e200, 2e200, 3e200], 2),
        ([-1e154, 1e154], 2),
        ([-1e308, 1e308], 0.5),
        ([math.ulp(0.0), 2 * math.ulp(0.0)], 2),
        ([1.0, 2.0, 3.0], 2),
    ],
)
def test_bollinger_handles_constant_prices_and_extreme_magnitudes(prices, multiplier):
    mean = fmean(prices)
    width = multiplier * pstdev(prices)
    bands = bollinger(prices, len(prices), multiplier)
    assert bands[:-1] == [None] * (len(prices) - 1)
    assert bands[-1] == pytest.approx((mean - width, mean, mean + width), rel=1e-12, abs=0)


@pytest.mark.parametrize("scale", [1e-150, 1e-20, 1.0, 1e8, 1e16, 1e150])
@pytest.mark.parametrize("window", [2, 3, 20, 200])
def test_bollinger_matches_exact_variance_for_small_price_changes(scale, window):
    rng = random.Random(42)
    prices = [scale * (1 + rng.uniform(-1e-6, 1e-6)) for _ in range(window + 20)]
    # A large multiplier makes width errors visible even when prices dwarf changes.
    multiplier = 1e6
    for index, band in enumerate(bollinger(prices, window, multiplier)):
        if index < window - 1:
            assert band is None
            continue
        sample = prices[index - window + 1 : index + 1]
        mean = fmean(sample)
        width = multiplier * pstdev(sample)
        assert band == pytest.approx((mean - width, mean, mean + width), rel=1e-12, abs=0)


@pytest.mark.parametrize(
    "calculate",
    [
        lambda x: sma(x, 2),
        lambda x: ema(x, 2),
        lambda x: rsi(x, 2),
        lambda x: macd(x, 1, 2, 2),
        lambda x: bollinger(x, 2, 2),
    ],
)
def test_gaps_restart_warmup_without_filling(calculate):
    left = [1, 2, 3, 4]
    right = [10, 9, 8, 7]
    assert calculate([*left, None, *right]) == [*calculate(left), None, *calculate(right)]


@pytest.mark.parametrize(
    "calculate",
    [
        lambda: sma([1], 0),
        lambda: ema([float("inf")], 1),
        lambda: rsi([1, 2], 1),
        lambda: macd([1, 2], 3, 2, 1),
        lambda: bollinger([1, 2], 2, float("nan")),
    ],
)
def test_invalid_calculation_inputs_are_rejected(calculate):
    with pytest.raises(ValueError):
        calculate()
