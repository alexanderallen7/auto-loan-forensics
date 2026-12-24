"""How good a forecast of loan outcomes is, deal by deal, in a form that can be added up and redrawn."""
from __future__ import annotations

import numpy as np

BINS = 1500
EDGES = np.concatenate([[0.0], np.geomspace(1e-5, 1.0, BINS)])
MIN_EVENTS = 10                                   # a deal needs this many of each outcome for an AUC of its own


def auc(y: np.ndarray, p: np.ndarray) -> float:
    """The chance that a loan that went bad was ranked above one that did not. Ties count half."""
    y = np.asarray(y, bool)
    bad, good = int(y.sum()), int((~y).sum())
    if not bad or not good:
        return float("nan")
    order = np.argsort(p, kind="stable")
    s = np.asarray(p)[order]
    edge = np.flatnonzero(np.concatenate([[True], s[1:] != s[:-1], [True]]))
    middle = np.repeat((edge[:-1] + edge[1:] + 1) / 2, np.diff(edge))              # average rank, from 1
    return float((middle[y[order]].sum() - bad * (bad + 1) / 2) / (bad * good))


def measure(y: np.ndarray, p: np.ndarray) -> dict:
    """Everything needed to score a model on one deal, and to add deals up later."""
    y, p = np.asarray(y, bool), np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    at = np.clip(np.searchsorted(EDGES, p, side="right") - 1, 0, BINS - 1)
    bad, good = int(y.sum()), int((~y).sum())
    return {"loans": len(y), "bad": bad, "auc": auc(y, p) if min(bad, good) >= MIN_EVENTS else float("nan"),
            "log_loss": float(-np.where(y, np.log(p), np.log1p(-p)).sum()), "brier": float(((p - y) ** 2).sum()), "expected": float(p.sum()),
            "hist_bad": np.bincount(at[y], minlength=BINS).astype(np.int32), "hist_good": np.bincount(at[~y], minlength=BINS).astype(np.int32),
            "hist_sum": np.bincount(at, p, BINS).astype(np.float32)}


def pooled_auc(bad: np.ndarray, good: np.ndarray) -> np.ndarray:
    """AUC from counts by bin of predicted risk, along the last axis."""
    below = np.cumsum(good, -1) - good
    with np.errstate(invalid="ignore", divide="ignore"):
        return (bad * (below + good / 2)).sum(-1) / (bad.sum(-1) * good.sum(-1))


def tenths(bad: np.ndarray, good: np.ndarray, expected: np.ndarray, parts: int = 10) -> list[dict]:
    """Loans in ten groups of about equal size by predicted risk: what was predicted and what happened."""
    count = bad + good
    share = (np.cumsum(count) - count / 2) / max(count.sum(), 1)
    group = np.minimum((share * parts).astype(int), parts - 1)
    out = []
    for g in range(parts):
        at = group == g
        n = count[at].sum()
        if n:
            out.append({"group": g + 1, "loans": int(n), "predicted": float(expected[at].sum() / n), "actual": float(bad[at].sum() / n)})
    return out
