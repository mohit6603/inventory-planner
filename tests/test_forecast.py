import numpy as np
import pytest

from app import forecast

PATTERN = np.array([0.6, 0.8, 1.0, 1.0, 1.1, 1.3, 1.2])


def steady_sales(level=20, days=126, seed=1):
    expected = level * PATTERN[np.arange(days) % 7]
    return np.random.default_rng(seed).poisson(expected).astype(float)[None, :], expected


def with_future(units, days=14):
    """Add days nobody knows yet."""
    known = np.ones(units.shape, dtype=bool)
    return np.pad(units, ((0, 0), (0, days))), np.pad(known, ((0, 0), (0, days)))


def test_learns_the_level_and_the_weekday_pattern():
    units, _ = steady_sales()
    ahead = forecast.expected_sales(*with_future(units)).expected[0, -14:]
    truth = 20 * PATTERN[np.arange(126, 140) % 7]
    assert ahead.sum() == pytest.approx(truth.sum(), rel=0.08)
    assert ahead.argmin() % 7 == truth.argmin() % 7  # the quiet weekday stays the quiet one


def test_unknown_days_are_never_learned_from():
    units, known = with_future(steady_sales()[0])
    garbage = np.where(known, units, 9999)
    assert np.array_equal(
        forecast.expected_sales(units, known).expected, forecast.expected_sales(garbage, known).expected
    )


def test_selling_out_does_not_look_like_demand_dropping():
    units, known = with_future(steady_sales()[0])
    normal = forecast.expected_sales(units, known).expected[0, -14:].sum()

    units[0, 110:126] = 0  # the shelf was empty for the last 16 days
    fooled = forecast.expected_sales(units, known).expected[0, -14:].sum()
    known[0, 110:126] = False
    aware = forecast.expected_sales(units, known).expected[0, -14:].sum()

    assert aware == pytest.approx(normal, rel=0.1)
    assert fooled < 0.75 * normal


def test_learns_how_shoppers_react_to_a_cheaper_competitor():
    rng = np.random.default_rng(3)
    gap = np.zeros((40, 126))
    gap[:, 70:90] = 0.25
    units = rng.poisson(15 * np.exp(-2.5 * gap)).astype(float)
    sensitivity, normal = forecast.price_sensitivity(units, np.ones_like(units, dtype=bool), gap, gap > 0.05)
    assert sensitivity.mean() == pytest.approx(2.5, abs=0.4)
    assert normal[:, 70:90].mean() == pytest.approx(15, rel=0.1)  # what would have sold otherwise


def test_a_product_that_was_never_undercut_gets_the_store_wide_sensitivity():
    rng = np.random.default_rng(4)
    gap = np.zeros((30, 126))
    gap[:29, 70:90] = 0.25
    units = rng.poisson(15 * np.exp(-3.0 * gap)).astype(float)
    sensitivity, _ = forecast.price_sensitivity(units, np.ones_like(units, dtype=bool), gap, gap > 0.05)
    assert sensitivity[29] == pytest.approx(3.0, abs=0.5)


def test_the_two_week_test_cannot_see_the_answer():
    units, _ = steady_sales()
    known, no_effect = np.ones(units.shape, dtype=bool), np.ones(units.shape)
    before = forecast.test_last_two_weeks(units, known, no_effect)
    units[0, -14:] *= 3
    after = forecast.test_last_two_weeks(units, known, no_effect)
    assert after.predicted == pytest.approx(before.predicted)
    assert after.sold > 2 * before.sold


def test_uncertainty_grows_with_time_but_slower_than_demand():
    one_week = forecast.uncertainty(70, 7, 3, 0)
    four_weeks = forecast.uncertainty(280, 28, 3, 0)
    assert one_week < four_weeks < 4 * one_week
