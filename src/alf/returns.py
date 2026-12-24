"""Yearly return on a group of loans, from its monthly cash (docs/plan.md, section 7).

The balance at cutoff is money out at month zero. Interest, principal and recoveries come back at the
end of each month. The yearly figure is 12 times the monthly internal rate of return, which is how a
loan's APR is quoted, so a loan that pays exactly as agreed earns its own rate.
"""
from __future__ import annotations

import numpy as np

LOW, HIGH = -0.95, 1.0                            # monthly rates searched
STEPS = 60


def monthly_rate(out: np.ndarray, back: np.ndarray, first_age: int = 1) -> np.ndarray:
    """Internal rate of return per month for many groups at once.

    `out` holds the balance at cutoff for each group and `back` the cash at ages `first_age`,
    `first_age` + 1, ... months in its last axis. A group that put nothing out, or got nothing back, has
    no rate.
    """
    out, back = np.asarray(out, float), np.asarray(back, float)
    months = np.arange(first_age, first_age + back.shape[-1])
    lo, hi = np.full(out.shape, LOW), np.full(out.shape, HIGH)
    for _ in range(STEPS):
        mid = (lo + hi) / 2
        with np.errstate(over="ignore", invalid="ignore"):
            worth = (back * np.exp(-np.log1p(mid)[..., None] * months)).sum(axis=-1)
        above = worth > out                       # the rate that sets worth equal to `out` is higher
        lo, hi = np.where(above, mid, lo), np.where(above, hi, mid)
    rate = (lo + hi) / 2
    return np.where((out > 0) & (back.sum(axis=-1) > 0), rate, np.nan)


def yearly_return(out: np.ndarray, back: np.ndarray, first_age: int = 1) -> np.ndarray:
    return 12 * monthly_rate(out, back, first_age)


def same_basis(par_yield: np.ndarray) -> np.ndarray:
    """A Treasury par yield, quoted on twice-a-year compounding, on the monthly basis used here."""
    return 12 * ((1 + np.asarray(par_yield, float) / 2) ** (1 / 6) - 1)


def closing_value(open_balance, late_balance, recovery_rate, how: str = "main", loss_per_dollar=0.0):
    """What the loans still open at the last report are worth.

    main  full value under 60 days late, the group's own recovery rate at 60 days or more
    high  every open balance at full value
    low   as main, with the balances under 60 days late marked down by the group's recent loss per
          dollar of balance that left the pool
    """
    open_balance, late_balance = np.asarray(open_balance, float), np.asarray(late_balance, float)
    if how == "high":
        return open_balance
    good, late = open_balance - late_balance, late_balance * np.clip(recovery_rate, 0, 1)
    if how == "main":
        return good + late
    if how == "low":
        return good * (1 - np.clip(loss_per_dollar, 0, 1)) + late
    raise ValueError(how)


def peak_band(returns: np.ndarray, usable: np.ndarray) -> np.ndarray:
    """Position of the rate band with the highest return, along the last axis."""
    return np.where(usable, returns, -np.inf).argmax(axis=-1)


def break_even_band(returns: np.ndarray, yardstick: np.ndarray, usable: np.ndarray) -> np.ndarray:
    """The lowest band from which that band and every higher one returned less than the yardstick, or
    -1 when the highest band still clears it."""
    returns = np.asarray(returns, float)
    short = np.where(usable, returns < np.asarray(yardstick)[..., None], True)
    tail = np.flip(np.logical_and.accumulate(np.flip(short, -1), -1), -1)       # all short from here up
    real = tail & usable
    return np.where(real.any(axis=-1), real.argmax(axis=-1), -1)
