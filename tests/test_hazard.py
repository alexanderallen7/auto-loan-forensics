"""The period-by-period model, against statsmodels and against simulated loans."""
from __future__ import annotations

import numpy as np
import pytest

from alf.risk import hazard as H


def simulate(n: int, seed: int = 1):
    """Loans with two binned inputs and known effects, watched for up to eight periods."""
    rng = np.random.default_rng(seed)
    bins = np.stack([rng.integers(0, 3, n), rng.integers(0, 4, n)], 1).astype(np.uint8)
    alpha = np.array([-4.0, -3.4, -3.1, -3.0, -3.0, -3.1, -3.3, -3.5])
    s = np.array([0.0, 0.6, 1.2])[bins[:, 0]] + np.array([0.0, -0.3, 0.2, 0.5])[bins[:, 1]]
    periods, event = np.zeros(n, int), np.zeros(n, bool)
    until = rng.integers(3, 9, n)
    for t in range(8):
        alive = (periods == t) & ~event & (t < until)
        hit = alive & (rng.random(n) < 1 / (1 + np.exp(-(alpha[t] + s))))
        periods[alive] = t + 1
        event |= hit
    return bins, periods, event, alpha, s


def test_the_solver_agrees_with_a_standard_package():
    import statsmodels.api as sm
    bins, periods, event, *_ = simulate(6000)
    level = np.stack([bins[:, 0], 3 + bins[:, 1]], 1)
    alpha, beta = H.fit(level, periods, event, 8, 7, ridge=1e-6)
    rows = [(i, t) for i in range(len(bins)) for t in range(periods[i])]
    i, t = np.array(rows).T
    X = np.zeros((len(i), 8 + 2 + 3))
    X[np.arange(len(i)), t] = 1
    for col, (j, v) in enumerate([(0, 1), (0, 2), (1, 1), (1, 2), (1, 3)]):
        X[:, 8 + col] = bins[i, j] == v
    y = event[i] & (t == periods[i] - 1)
    ref = sm.Logit(y.astype(float), X).fit(disp=0).params
    assert np.allclose(alpha + beta[0] + beta[3], ref[:8], atol=1e-4)
    assert np.allclose([beta[1] - beta[0], beta[2] - beta[0], beta[4] - beta[3], beta[5] - beta[3], beta[6] - beta[3]], ref[8:], atol=1e-4)


def test_an_empty_bin_gets_no_effect_and_the_answer_does_not_depend_on_the_split():
    bins, periods, event, *_ = simulate(4000, 2)
    level = np.stack([bins[:, 0], 3 + bins[:, 1]], 1)
    one, many = H.fit(level, periods, event, 8, 9, blocks=1), H.fit(level, periods, event, 8, 9, blocks=7)
    assert np.allclose(one[0], many[0], atol=1e-8) and np.allclose(one[1], many[1], atol=1e-8) and np.all(one[1][7:] == 0)


def test_only_whole_periods_that_were_public_are_used():
    event, age = np.array([1, 1, 2, 0, 0, 1, 1]), np.array([4, 10, 9, 14, 5, 1, 9])
    periods, off, paid = H.exposure(event, age, np.full(7, 11))
    # Eleven months are known, so nine count: the charge-off in month 10 is not seen yet.
    assert periods.tolist() == [2, 3, 3, 3, 1, 1, 3]
    assert off.tolist() == [True, False, False, False, False, True, True] and paid.tolist() == [False, False, True, False, False, False, False]
    assert H.exposure(event, age, np.zeros(7, int))[0].max() == 0


def test_two_ways_out_add_up():
    """A 2% chance of a charge-off and 8% of a payoff in every period."""
    off, paid = np.full((1, 12), 0.02, np.float32), np.full((1, 12), 0.08, np.float32)
    by_end, lost = H.follow(off, paid, np.full((1, 12), 1000.0, np.float32))
    expected = 0.02 * (1 - 0.9 ** np.arange(1, 13)) / 0.1
    assert np.allclose(by_end[0], expected, atol=1e-6) and lost.sum() == pytest.approx(1000 * expected[-1], rel=1e-5)
    both, _ = H.follow(np.full((1, 3), 0.7, np.float32), np.full((1, 3), 0.7, np.float32), np.ones((1, 3), np.float32))
    assert both[0, -1] == pytest.approx(0.5)


def test_the_scheduled_balance_is_the_one_on_a_loan_statement():
    got = H.scheduled(np.array([20_000.0]), np.array([0.18]), np.array([60]), 24)[0]
    r, pay = 0.015, 20_000 * 0.015 / (1 - 1.015 ** -60)
    exact = lambda m: 20_000 * (1 + r) ** m - pay * ((1 + r) ** m - 1) / r
    assert got[0] == pytest.approx(exact(1.5), rel=1e-5) and got[9] == pytest.approx(exact(28.5), rel=1e-5) and got[20:].max() == 0
    assert H.scheduled(np.array([12_000.0]), np.array([0.0]), np.array([24]), 1)[0, 0] == pytest.approx(12_000 * (1 - 1.5 / 24), rel=1e-4)


def test_effects_turn_into_chances():
    e = H.Effects(off=(np.array([-3.0, -2.0]), np.array([0.0, 1.0, 0.5])), paid=(np.array([-1.0, -1.0]), np.zeros(3)), level=np.array([[0, 1], [2, 2]]))
    off, paid = e.chances(np.array([[1, 0]], np.uint8), 3)
    assert off[0] == pytest.approx(1 / (1 + np.exp(-(np.array([-3.0, -2.0, -2.0]) + 1.5))), rel=1e-5) and paid.shape == (1, 3)
