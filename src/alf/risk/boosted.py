"""Gradient boosting on the same inputs, one row per loan and period."""
from __future__ import annotations

import lightgbm as lgb
import numpy as np

from .. import config
from .frame import AT

CATEGORIES = ("state", "lender", "income_check", "job_check", "vehicle_type")
EVENT_ROWS, OTHER_ROWS = 600_000, 2_000_000      # at most this many rows of each kind, weighted back up
BASE = dict(objective="binary", learning_rate=0.05, feature_fraction=0.8, max_bin=255, cat_smooth=50.0, verbose=-1, deterministic=True, force_col_wise=True, seed=config.SEED % 100_000)
GRID = [dict(num_leaves=leaves, min_data_in_leaf=smallest) for leaves in (15, 63) for smallest in (200, 2000)]
TREES = (100, 200, 400)


def rows(periods: np.ndarray, event: np.ndarray, rng: np.random.Generator, first: np.ndarray | None = None, limits=(EVENT_ROWS, OTHER_ROWS)):
    """(loan, period, outcome, weight) for a sample of loan-periods. Every period a loan was watched for
    is a row, from the one after `first` on. Rows left out are made up for by the weight of those kept."""
    first = np.zeros(len(periods), np.int64) if first is None else np.minimum(first, periods).astype(np.int64)
    count = periods.astype(np.int64) - first
    hit = event & (count > 0)
    total, hits = int(count.sum()), int(hit.sum())
    take_hit, take_other = min(1.0, limits[0] / max(hits, 1)), min(1.0, limits[1] / max(total - hits, 1))
    parts = []
    for a in range(0, len(periods), 400_000):
        c = count[a:a + 400_000]
        i = np.repeat(np.arange(a, a + len(c)), c)
        start = np.cumsum(c) - c
        t = np.arange(len(i)) - np.repeat(start, c) + first[i]
        y = event[i] & (t == periods[i] - 1)
        keep = rng.random(len(i)) < np.where(y, take_hit, take_other)
        parts.append((i[keep].astype(np.int32), t[keep].astype(np.int16), y[keep]))
    i, t, y = (np.concatenate([p[k] for p in parts]) for k in range(3))
    return i, t, y, np.where(y, 1 / take_hit, 1 / take_other).astype(np.float32)


def table(x: np.ndarray, columns: list[int], loan: np.ndarray, period: np.ndarray) -> np.ndarray:
    out = np.empty((len(loan), len(columns) + 1), np.float32)
    for j, c in enumerate(columns):
        out[:, j] = x[loan, c]
    out[:, -1] = period + 1
    return out


class Boosted:
    def __init__(self, names: list[str], settings: dict, trees: int, threads: int = 0):
        self.names, self.settings, self.trees = list(names), dict(settings), trees
        self.columns = [AT[n] for n in self.names]
        self.threads = threads or config.threads()

    def _train(self, x, periods, event, seed: int) -> lgb.Booster:
        i, t, y, w = rows(periods, event, np.random.default_rng(seed))
        labels = [*self.names, "period"]
        data = lgb.Dataset(table(x, self.columns, i, t), y.astype(np.float32), weight=w, feature_name=labels, free_raw_data=True,
                           categorical_feature=[n for n in CATEGORIES if n in self.names], params={"max_bin": BASE["max_bin"], "verbose": -1})
        return lgb.train({**BASE, **self.settings, "num_threads": self.threads}, data, num_boost_round=self.trees)

    def fit(self, x: np.ndarray, periods: np.ndarray, off: np.ndarray, paid: np.ndarray) -> "Boosted":
        self.off = self._train(x, periods, off, config.SEED)
        self.paid = self._train(x, periods, paid, config.SEED + 1)
        self.last = int(periods.max())
        return self

    def chances(self, x: np.ndarray, T: int) -> tuple[np.ndarray, np.ndarray]:
        n = len(x)
        loan, period = np.tile(np.arange(n), T), np.repeat(np.minimum(np.arange(T), self.last - 1), n)
        full = table(x, self.columns, loan, period)
        return tuple(m.predict(full, num_threads=self.threads).reshape(T, n).T.astype(np.float32) for m in (self.off, self.paid))


def choose(x: np.ndarray, before: tuple, after: np.ndarray, event: np.ndarray, names: list[str], threads: int = 0) -> tuple[dict, int, list[dict]]:
    """Settings picked once: fit on what was public by one date, score on the periods that became public by a
    later one. `before` is (periods, off, paid) at the first date, and `after` the periods known at the second."""
    periods, off, _ = before
    done = off | before[2]
    still = ~done & (after > periods)
    i, t, y, w = rows(np.where(still, after, periods), event & still, np.random.default_rng(config.SEED + 2), first=periods)
    table_, tried = [], []
    for settings in GRID:
        m = Boosted(names, settings, max(TREES), threads)
        booster = m._train(x, periods, off, config.SEED)
        full = table(x, m.columns, i, np.minimum(t, int(periods.max()) - 1))
        for trees in TREES:
            p = np.clip(booster.predict(full, num_iteration=trees, num_threads=m.threads), 1e-7, 1 - 1e-7)
            loss = float(-(w * np.where(y, np.log(p), np.log1p(-p))).sum() / w.sum())
            tried.append({**settings, "trees": trees, "log_loss": loss})
    best = min(tried, key=lambda r: r["log_loss"])
    return {k: best[k] for k in GRID[0]}, best["trees"], tried
