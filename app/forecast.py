"""Demand forecasting: seasonal exponential smoothing in plain NumPy, aware of competitor prices.

    sales on a day  =  level  x  weekday pattern  x  price effect

    level     how many a product sells on a typical day, updated a little every day
    weekday   how each day of the week differs (1.2 = 20% above a typical day)
    price     how much is lost while a competitor is cheaper

(A trend term, which would make this full Holt-Winters, was tried and did not make the forecasts any better.)

The model walks through the days in order. Before it sees a day's sales it writes down what it expected,
then adjusts by how wrong it was. Days that are not `known` are predicted but never learned from. That one
idea covers every use:

    the future          nothing has been sold yet
    sold-out days       zero sales does not mean zero demand
    testing             hide the last two weeks, predict them, compare with what really sold
    competitor impact   hide the days a competitor was cheaper, compare with what really sold
"""

from itertools import product
from typing import NamedTuple

import numpy as np

WARM_UP = 28  # the first four weeks set the starting point and are not scored
TEST_DAYS = 14

# How fast the level and the weekday pattern react to a surprise. Each product gets the pair that would have
# predicted its own past best.
SETTINGS = np.array(list(product((0.03, 0.06, 0.12, 0.25), (0.02, 0.08))))

# Candidate price sensitivities: 2.0 means being 10% dearer costs roughly 18% of sales (1 - e^-0.2).
SENSITIVITIES = np.arange(0, 6.01, 0.1)


class Forecast(NamedTuple):
    expected: np.ndarray  # [product, day] units the model expected, for every day asked about
    daily_miss: np.ndarray  # [product] typical size of a one-day miss, in units


def expected_sales(units: np.ndarray, known: np.ndarray, price_effect: np.ndarray | None = None) -> Forecast:
    """Predict every day from the known days before it.

    units:        [product, day] units sold. The value is ignored wherever `known` is False.
    known:        [product, day] True where the sales figure can be trusted.
    price_effect: [product, day] share of normal sales left while a competitor is cheaper (1 = no effect).
    """
    n_products, n_days = units.shape
    effect = np.ones_like(units, dtype=float) if price_effect is None else price_effect
    y = np.where(known, units, 0).astype(float)
    react_level, react_weekday = SETTINGS.T

    level, weekday = _starting_point(y[:, :WARM_UP] / effect[:, :WARM_UP], known[:, :WARM_UP])
    level = np.repeat(level[:, None], len(SETTINGS), axis=1)
    weekday = np.repeat(weekday[:, None, :], len(SETTINGS), axis=1)
    expected = np.empty((n_products, n_days, len(SETTINGS)))

    for day in range(n_days):
        today = weekday[:, :, day % 7]
        expected[:, day] = level * today * effect[:, day, None]

        sold = y[:, day, None] / effect[:, day, None]  # what would have sold at a matched price
        learn = known[:, day, None]
        new_level = np.maximum(react_level * sold / today + (1 - react_level) * level, 0.01)
        new_today = react_weekday * sold / new_level + (1 - react_weekday) * today
        level = np.where(learn, new_level, level)
        weekday[:, :, day % 7] = np.where(learn, np.clip(new_today, 0.1, 4), today)

    scored = known.copy()
    scored[:, :WARM_UP] = False
    misses = np.where(scored[:, :, None], y[:, :, None] - expected, 0)
    squared = (misses**2).sum(axis=1) / np.maximum(scored.sum(axis=1), 1)[:, None]
    best = squared.argmin(axis=1)
    rows = np.arange(n_products)
    return Forecast(expected[rows, :, best], np.sqrt(squared[rows, best]))


def _starting_point(y: np.ndarray, known: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Average day and average weekday pattern over the first four weeks."""
    level = np.maximum(y.sum(axis=1) / np.maximum(known.sum(axis=1), 1), 0.05)
    weekday = np.ones((len(y), 7))
    for d in range(7):
        days = known[:, d::7].sum(axis=1)
        average = y[:, d::7].sum(axis=1) / np.maximum(days, 1)
        # Four Mondays is not much evidence, so meet halfway between what they say and "no pattern".
        weekday[:, d] = np.where(days > 0, (average / level + 1) / 2, 1)
    return level, weekday / weekday.mean(axis=1, keepdims=True)


def price_sensitivity(
    units: np.ndarray, known: np.ndarray, gap: np.ndarray, undercut: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Learn from past undercuts how hard each product's sales react to a cheaper competitor.

    gap: [product, day] how much dearer we were than the cheapest competitor (0.1 = 10%).
    undercut: [product, day] the days that count as being undercut.

    Predict the undercut days as if nothing had happened, then find the sensitivity that best explains how
    far real sales fell short. Every product starts from the store-wide answer and moves towards its own as
    evidence builds up, so a product that was never undercut still gets a sensible number.

    Returns the sensitivity of each product and the [product, day] sales expected had nobody undercut us.
    """
    normal = expected_sales(units, known & ~undercut).expected
    days = known & undercut
    days[:, :WARM_UP] = False

    # Poisson log-likelihood of the undercut days for every candidate sensitivity: [product, candidate]
    fit = np.empty((len(units), len(SENSITIVITIES)))
    for i, s in enumerate(SENSITIVITIES):
        fit[:, i] = np.where(days, -s * gap * units - normal * np.exp(-s * gap), 0).sum(axis=1)

    store_wide = SENSITIVITIES[(fit.sum(axis=0) - (SENSITIVITIES - 2) ** 2).argmax()]
    own = fit - (SENSITIVITIES - store_wide) ** 2 / (2 * 0.5**2)
    return SENSITIVITIES[own.argmax(axis=1)], normal


class Accuracy(NamedTuple):
    predicted: np.ndarray  # [product] units the model expected over the two test weeks
    sold: np.ndarray  # [product] units really sold
    typical_error: float  # median miss as a share of real sales
    naive_error: float  # the same for the guess "the last two weeks will repeat"
    drift: float  # extra forecast error that builds up over days, as a share of demand


def test_last_two_weeks(units: np.ndarray, known: np.ndarray, price_effect: np.ndarray) -> Accuracy:
    """Pretend it is two weeks ago, forecast, and compare with what really happened since."""
    start = units.shape[1] - TEST_DAYS
    hidden = known.copy()
    hidden[:, start:] = False
    # Two weeks ago nobody knew how competitor prices would move, so hold them where they were.
    effect = price_effect.copy()
    effect[:, start:] = effect[:, start - 1, None]
    forecast = expected_sales(units, hidden, effect)

    compared = known[:, start:]  # sold-out days say nothing about demand
    predicted = np.where(compared, forecast.expected[:, start:], 0).sum(axis=1)
    sold = np.where(compared, units[:, start:], 0).sum(axis=1)
    before = np.where(compared, units[:, start - TEST_DAYS : start], 0).sum(axis=1)

    judged = sold >= 20  # below that, one sale more or less swings the percentage too much
    error = np.abs(predicted - sold)[judged] / sold[judged]
    naive = np.abs(before - sold)[judged] / sold[judged]

    noise = compared.sum(axis=1) * forecast.daily_miss**2
    extra = ((predicted - sold) ** 2 - noise)[judged] / predicted[judged] ** 2
    drift = float(np.sqrt(max(np.mean(np.clip(extra, -0.25, 0.25)), 0.0)))
    return Accuracy(predicted, sold, float(np.median(error)), float(np.median(naive)), drift)


def uncertainty(demand: np.ndarray, days: np.ndarray | int, daily_miss: np.ndarray, drift: float) -> np.ndarray:
    """Standard deviation of total demand over several days.

    Day-to-day randomness partly cancels out (it grows with the square root of the days). Being wrong about
    the level does not (it grows with the demand itself).
    """
    return np.sqrt(days * daily_miss**2 + (drift * demand) ** 2)
