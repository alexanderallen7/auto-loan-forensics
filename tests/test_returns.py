"""Returns worked out by hand or by a formula, against the code."""
from __future__ import annotations

import numpy as np
import pytest

from alf.returns import break_even_band, closing_value, monthly_rate, peak_band, same_basis, yearly_return


def level_loan(balance: float, apr: float, months: int) -> np.ndarray:
    r = apr / 12
    return np.full(months, balance * r / (1 - (1 + r) ** -months))


@pytest.mark.parametrize("apr", [0.0299, 0.0999, 0.2130, 0.2999])
def test_a_loan_that_pays_as_agreed_earns_its_own_rate(apr):
    assert yearly_return(20_000, level_loan(20_000, apr, 72)) == pytest.approx(apr, abs=1e-9)


def test_paying_off_early_at_par_does_not_change_the_rate():
    apr, balance, cash = 0.18, 10_000.0, []
    pay = level_loan(10_000, apr, 60)[0]
    for month in range(1, 15):
        interest = balance * apr / 12
        balance -= pay - interest
        cash.append(pay)
    cash[-1] += balance
    assert yearly_return(10_000, np.array(cash)) == pytest.approx(apr, abs=1e-9)


def test_total_loss_and_half_back():
    assert np.isnan(yearly_return(100, np.zeros(12)))
    assert monthly_rate(100, np.array([50.0])) == pytest.approx(-0.5, abs=1e-9)


def test_losses_come_straight_off_the_return():
    """A pool that loses a steady 1% of its balance a month, on interest of 2% a month, nets 1%."""
    balance, cash = 1000.0, []
    for _ in range(400):
        cash.append(balance * 0.02 + balance * 0.05)
        balance -= balance * 0.05 + balance * 0.01
    assert monthly_rate(1000, np.array(cash)) == pytest.approx(0.01, abs=1e-6)


def test_groups_are_worked_out_independently():
    out = np.array([[100.0, 200.0], [100.0, 0.0]])
    back = np.zeros((2, 2, 24))
    back[0, 0], back[0, 1] = level_loan(100, 0.06, 24), level_loan(200, 0.24, 24)
    back[1, 0, 5] = 100 * 1.01 ** 6
    got = yearly_return(out, back)
    assert got[0] == pytest.approx([0.06, 0.24], abs=1e-9)
    assert got[1, 0] == pytest.approx(0.12, abs=1e-9) and np.isnan(got[1, 1])


def test_treasury_yield_on_the_same_basis():
    assert same_basis(0.0) == 0
    y = same_basis(0.0441)
    assert (1 + y / 12) ** 12 == pytest.approx((1 + 0.0441 / 2) ** 2)
    assert 0.0436 < y < 0.0441


def test_closing_values_are_in_order():
    low, main, high = (closing_value(1000, 100, 0.4, how, 0.05) for how in ("low", "main", "high"))
    assert (low, main, high) == (900 * 0.95 + 40, 940, 1000)


def test_peak_and_break_even():
    r = np.array([[0.02, 0.05, 0.07, 0.04, 0.01], [0.02, 0.05, 0.07, 0.08, 0.09], [0.01, 0.01, 0.05, 0.01, 0.99]])
    usable = np.array([[True] * 5, [True] * 5, [True, True, True, True, False]])
    bar = np.array([0.045, 0.045, 0.045])
    assert peak_band(r, usable).tolist() == [2, 4, 2]                  # the thin last band is not used
    assert break_even_band(r, bar, usable).tolist() == [3, -1, 3]
