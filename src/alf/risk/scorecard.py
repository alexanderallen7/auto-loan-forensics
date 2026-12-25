"""The scorecard: every input cut into bins fixed in advance, with the direction of the bins checked.

A bank can read it line by line. Where a higher bin should mean more risk and the data says otherwise,
neighboring bins are merged until the order holds.
"""
from __future__ import annotations

import numpy as np

from .. import config
from . import hazard
from .frame import AT, FEATURES, LENDERS

MISSING = -1
# Input: lower edges of its bins after the first, and the direction of risk as the value goes up.
BINS: dict[str, tuple[tuple, int]] = {
    "score": ((500, 520, 540, 560, 580, 600, 620, 640, 660, 680, 700, 720, 740, 760, 780, 800), -1),
    "rate": (config.RATE_EDGES[1:], 1),
    "amount": ((10_000, 15_000, 20_000, 25_000, 30_000, 40_000, 50_000), 0),
    "term": ((49, 61, 67, 73, 76), 1),
    "since_made": ((2, 4, 7, 13, 25), 0),
    "left_share": ((0.5, 0.7, 0.85, 0.95, 1.0), 0),
    "pti": ((0.04, 0.06, 0.08, 0.10, 0.12, 0.15), 1),
    "ltv": ((0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.6), 1),
    "vehicle_value": ((8_000, 12_000, 16_000, 20_000, 25_000, 35_000), 0),
    "used": ((1,), 1),
    "vehicle_age": ((1, 2, 4, 6, 9), 1),
    "co_borrower": ((1,), -1),
    "income_check": ((2, 3, 4, 5, 6), 0),
    "job_check": ((2, 3, 4), 0),
    "days_late": ((1, 15, 30), 1),
    "subsidized": ((1,), 0),
    # The scorecard leaves these two out (plan change 48). risk.stress adds them back to see what they are worth.
    "months_left": ((25, 37, 49, 61, 67, 73), 0),
    "vehicle_type": ((2, 3, 4), 0),
}
STATE_GROUPS = 5


def bins_of(name: str) -> int:
    """Bins of an input, counting one for a missing value."""
    if name == "state":
        return STATE_GROUPS + 1
    if name == "lender":
        return len(LENDERS) + 1
    return len(BINS[name][0]) + 2


def cut(x: np.ndarray, names: list[str], state_group: np.ndarray | None = None) -> np.ndarray:
    """(loan, input) bin positions. The last bin of each input is for a missing value."""
    out = np.empty((len(x), len(names)), np.uint8)
    for j, name in enumerate(names):
        v = x[:, AT[name]]
        known = np.isfinite(v)
        if name == "state":
            groups = np.append(state_group, STATE_GROUPS)
            out[:, j] = groups[np.where(known, v, len(groups) - 1).astype(int)]
        elif name == "lender":
            out[:, j] = np.where(known, v, len(LENDERS)).astype(np.uint8)
        else:
            edges = np.asarray(BINS[name][0], np.float32)
            out[:, j] = np.where(known, np.searchsorted(edges, v, side="right"), len(edges) + 1)
    return out


def group_states(state: np.ndarray, off: np.ndarray, periods: np.ndarray, count: int = 51) -> np.ndarray:
    """States in five groups of about equal size by how often their loans were charged off, in the training data only."""
    known = np.isfinite(state)
    s = state[known].astype(int)
    seen, hits = np.bincount(s, periods[known], count), np.bincount(s, off[known], count)
    whole = hits.sum() / max(seen.sum(), 1)
    rate = (hits + 200 * whole) / (seen + 200)                                   # a thin state is pulled to the average
    order = np.argsort(rate)
    share = np.cumsum(seen[order]) - seen[order] / 2
    out = np.empty(count, np.uint8)
    out[order] = np.minimum((share / max(seen.sum(), 1) * STATE_GROUPS).astype(int), STATE_GROUPS - 1)
    return out


def pooled(values: np.ndarray, weight: np.ndarray, direction: int) -> np.ndarray:
    """Which bins have to be merged for the values to run one way: neighbors that break the order share a
    number in the answer."""
    blocks: list[list] = []
    for i, (v, w) in enumerate(zip(values * direction, np.maximum(weight, 1e-9))):
        blocks.append([v, w, [i]])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0] + 1e-9:
            b, a = blocks.pop(), blocks.pop()
            blocks.append([(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1], a[2] + b[2]])
    out = np.empty(len(values), int)
    for k, (_, _, members) in enumerate(blocks):
        out[members] = k
    return out


class Scorecard:
    """Fits both hazards on binned inputs."""

    def __init__(self, names: list[str]):
        self.names = list(names)

    def fit(self, x: np.ndarray, periods: np.ndarray, off: np.ndarray, paid: np.ndarray) -> "Scorecard":
        self.state_group = group_states(x[:, AT["state"]], off, periods) if "state" in self.names else None
        bins = cut(x, self.names, self.state_group)
        T = int(periods.max())
        sizes = [bins_of(n) for n in self.names]
        width = max(sizes)
        plain = np.full((len(sizes), width), 0, np.int16)
        start = np.concatenate([[0], np.cumsum(sizes)[:-1]])
        for j, (s, k) in enumerate(zip(start, sizes)):
            plain[j, :k] = s + np.arange(k)
            plain[j, k:] = s + k - 1
        K = int(sum(sizes))
        self.level, self.merged = plain.copy(), {}
        seen = [np.bincount(bins[:, j], periods, k) for j, k in enumerate(sizes)]
        for _ in range(6):                                                       # merge, fit again, until the order holds
            at = self.level[np.arange(len(sizes)), bins]
            alpha, beta = hazard.fit(at, periods, off, T, K)
            changed = False
            for j, name in enumerate(self.names):
                direction = BINS[name][1] if name in BINS else 0
                k = sizes[j] - 1                                                 # the bin for missing values stands apart
                if not direction or k < 2:
                    continue
                joined = pooled(beta[self.level[j, :k]], seen[j][:k], direction)
                new = np.array([self.level[j, :k][joined == b].min() for b in joined])
                if (new != self.level[j, :k]).any():
                    self.level[j, :k], changed = new, True
            if not changed:
                break
        self.off = (alpha, beta)
        self.paid = hazard.fit(plain[np.arange(len(sizes)), bins], periods, paid, T, K)
        self.plain, self.sizes, self.seen = plain, sizes, seen
        self._new_lender(bins, periods)
        return self

    def _new_lender(self, bins: np.ndarray, periods: np.ndarray) -> None:
        """A lender with no history gets the average effect of the lenders in the data."""
        if "lender" not in self.names:
            return
        j = self.names.index("lender")
        for table, (_, beta) in ((self.level, self.off), (self.plain, self.paid)):
            seen = self.seen[j]
            old = seen > 0
            if old.any() and not old.all():
                beta[table[j, :len(seen)][~old]] = np.average(beta[table[j, :len(seen)][old]], weights=seen[old])

    def chances(self, x: np.ndarray, T: int) -> tuple[np.ndarray, np.ndarray]:
        bins = cut(x, self.names, self.state_group)
        out = []
        for table, (alpha, beta) in ((self.level, self.off), (self.plain, self.paid)):
            a = np.concatenate([alpha, np.full(max(0, T - len(alpha)), alpha[-1])])[:T]
            s = beta[table[np.arange(bins.shape[1]), bins]].sum(1)
            out.append((1 / (1 + np.exp(-(a[None, :] + s[:, None])))).astype(np.float32))
        return out[0], out[1]


FULL = ["score", "rate", "amount", "term", "since_made", "left_share", "pti", "ltv", "vehicle_value", "used", "vehicle_age", "co_borrower",
        "income_check", "job_check", "state", "days_late", "subsidized", "lender"]
assert set(FULL) <= set(FEATURES)
