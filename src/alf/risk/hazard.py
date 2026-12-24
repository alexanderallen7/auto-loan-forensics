"""The chance that an open loan is charged off, or pays off, in each three-month period.

Each of the two is a logistic model with one effect per period and one effect per bin of each input. A
loan's inputs do not change from period to period, so the sums are worked out loan by loan instead of
from a table with a row per loan and period, which would be ten times the size.
"""
from __future__ import annotations

from dataclasses import dataclass

import numba as nb
import numpy as np

RIDGE = 1.0                                      # a light pull to zero, so an empty bin gets no effect


@nb.njit(parallel=True, cache=True, fastmath=True)
def _sums(level: np.ndarray, periods: np.ndarray, event: np.ndarray, alpha: np.ndarray, beta: np.ndarray, blocks: int):
    """Log likelihood, gradient and information of the whole sample. `level` holds, for each loan and input,
    the position of its bin among all effects. `event` is 1 when the loan's last period ends with one."""
    n, p = level.shape
    T, K = len(alpha), len(beta)
    like = np.zeros(blocks)
    grad = np.zeros((blocks, T + K))
    info = np.zeros((blocks, T + K, T + K))
    size = n // blocks + 1
    for b in nb.prange(blocks):
        g, h = np.zeros(T + K), np.zeros((T + K, T + K))
        total = 0.0
        for i in range(b * size, min(n, (b + 1) * size)):
            last = periods[i]
            if last == 0:
                continue
            s = 0.0
            for j in range(p):
                s += beta[level[i, j]]
            sum_p, sum_w = 0.0, 0.0
            for t in range(last):
                eta = alpha[t] + s
                q = 1.0 / (1.0 + np.exp(-eta))
                w = q * (1.0 - q)
                y = 1.0 if (event[i] and t == last - 1) else 0.0
                total += y * eta - (np.log1p(np.exp(eta)) if eta < 30 else eta)
                g[t] += y - q
                h[t, t] += w
                sum_p += q
                sum_w += w
                for j in range(p):
                    h[t, T + level[i, j]] += w
            left = (1.0 if event[i] else 0.0) - sum_p
            for j in range(p):
                a = T + level[i, j]
                g[a] += left
                h[a, a] += sum_w
                for k in range(j + 1, p):
                    c = T + level[i, k]
                    if a < c:
                        h[a, c] += sum_w
                    else:
                        h[c, a] += sum_w
        like[b], grad[b], info[b] = total, g, h
    return like.sum(), grad, info


def fit(level: np.ndarray, periods: np.ndarray, event: np.ndarray, T: int, K: int, ridge: float = RIDGE, start: tuple | None = None,
        blocks: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Newton steps to the best period effects and bin effects."""
    blocks = blocks or nb.get_num_threads()
    level, periods, event = level.astype(np.int16), periods.astype(np.int16), event.astype(np.uint8)
    at_risk = np.array([(periods > t).sum() for t in range(T)], float)
    hits = np.bincount(np.maximum(periods - 1, 0), weights=event * (periods > 0), minlength=T)[:T]
    rate = np.clip((hits + 0.5) / (at_risk + 1.0), 1e-6, 0.5)
    alpha, beta = (np.log(rate / (1 - rate)), np.zeros(K)) if start is None else (start[0].copy(), start[1].copy())
    pull = np.concatenate([np.full(T, 1e-6), np.full(K, ridge)])
    anchor = np.concatenate([np.log(rate / (1 - rate)), np.zeros(K)])
    score = lambda a, b, like: like - 0.5 * (pull * (np.concatenate([a, b]) - anchor) ** 2).sum()
    like, grad, info = _sums(level, periods, event, alpha, beta, blocks)
    now = score(alpha, beta, like)
    for _ in range(30):
        g, h = grad.sum(0), info.sum(0)
        h = np.triu(h) + np.triu(h, 1).T
        at = np.concatenate([alpha, beta])
        step = np.linalg.solve(h + np.diag(pull), g - pull * (at - anchor))
        size = 1.0
        while True:
            new = at + size * step
            like, grad, info = _sums(level, periods, event, new[:T], new[T:], blocks)
            then = score(new[:T], new[T:], like)
            if then >= now - 1e-9 or size < 1e-4:
                break
            size /= 2
        alpha, beta, gained, now = new[:T], new[T:], then - now, then
        if gained < 1e-6 * max(1.0, abs(now)) * 1e-3 or np.abs(step).max() < 1e-6:
            break
    return alpha, beta


def exposure(event: np.ndarray, age: np.ndarray, known: np.ndarray, period: int = 3) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Periods each loan was watched for, and whether the last one ended in a charge-off or a payoff.

    `event` is 1 for a charge-off, 2 for a payoff and 0 for a loan still open, or out of sight, after `age`.
    `known` is the deal's age in the last report public at the time. Only whole periods count.
    """
    whole = known // period
    seen = (event > 0) & (age <= whole * period)
    periods = np.where(seen, -(-age // period), np.minimum(age, known) // period)
    periods = np.maximum(periods, 0)
    return periods.astype(np.int16), seen & (event == 1), seen & (event == 2)


@nb.njit(cache=True, parallel=True, fastmath=True)
def follow(off: np.ndarray, paid: np.ndarray, planned: np.ndarray):
    """From the chances in each period to the chance of a charge-off by the end of each, and the balance
    expected to be charged off in each. Rows are loans, columns are periods."""
    n, T = off.shape
    by_end = np.empty((n, T), np.float32)
    lost = np.empty((n, T), np.float32)
    for i in nb.prange(n):
        left, gone = 1.0, 0.0
        for t in range(T):
            a, b = off[i, t], paid[i, t]
            if a + b > 1.0:
                a, b = a / (a + b), b / (a + b)
            now = left * a
            gone += now
            lost[i, t] = now * planned[i, t]
            left *= 1.0 - a - b
            by_end[i, t] = gone
    return by_end, lost


def scheduled(opening: np.ndarray, rate: np.ndarray, months: np.ndarray, T: int, period: int = 3) -> np.ndarray:
    """The balance a loan would have in the middle of each period if it paid exactly as agreed."""
    m = (np.arange(T) + 0.5) * period
    r, n = np.maximum(np.asarray(rate, float), 1e-7)[:, None] / 12, np.maximum(np.asarray(months, float), 1)[:, None]
    grown = np.expm1(n * np.log1p(r))
    left = 1 - np.expm1(np.minimum(m, n) * np.log1p(r)) / grown
    return (np.asarray(opening, float)[:, None] * np.clip(left, 0, 1)).astype(np.float32)


@dataclass
class Effects:
    """A fitted pair of hazards on binned inputs."""
    off: tuple[np.ndarray, np.ndarray]
    paid: tuple[np.ndarray, np.ndarray]
    level: np.ndarray                             # input, bin -> position of the effect

    def chances(self, bins: np.ndarray, T: int) -> tuple[np.ndarray, np.ndarray]:
        """(loan, period) chances of a charge-off and of a payoff. Periods beyond the data keep the last effect."""
        at = self.level[np.arange(bins.shape[1]), bins]
        out = []
        for alpha, beta in (self.off, self.paid):
            a = np.concatenate([alpha, np.full(max(0, T - len(alpha)), alpha[-1])])[:T]
            out.append((1 / (1 + np.exp(-(a[None, :] + beta[at].sum(1)[:, None])))).astype(np.float32))
        return out[0], out[1]
