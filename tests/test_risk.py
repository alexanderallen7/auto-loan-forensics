"""Bins, sampling, scores and the guards against looking ahead."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from alf.risk import boosted as B, frame as F, score as M, scorecard as S


def test_auc_agrees_with_scikit_learn_with_ties():
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
    rng = np.random.default_rng(3)
    p = np.round(rng.beta(1, 8, 5000), 2)
    y = rng.random(5000) < p
    got = M.measure(y, p)
    assert got["auc"] == pytest.approx(roc_auc_score(y, p), abs=1e-12)
    assert got["log_loss"] / 5000 == pytest.approx(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6)), rel=1e-9) and got["brier"] / 5000 == pytest.approx(brier_score_loss(y, p), rel=1e-6)
    assert M.pooled_auc(got["hist_bad"], got["hist_good"]) == pytest.approx(got["auc"], abs=2e-3)
    groups = M.tenths(got["hist_bad"], got["hist_good"], got["hist_sum"])
    assert sum(g["loans"] for g in groups) == 5000 and sum(g["actual"] * g["loans"] for g in groups) == pytest.approx(y.sum())


def test_bins_keep_missing_apart():
    x = np.full((4, len(F.FEATURES)), np.nan, np.float32)
    x[:, F.AT["score"]] = [499, 500, 850, np.nan]
    x[:, F.AT["state"]] = [0, 50, 3, np.nan]
    x[:, F.AT["lender"]] = [0, 25, 3, np.nan]
    bins = S.cut(x, ["score", "state", "lender"], np.arange(51, dtype=np.uint8) % 5)
    assert bins[:, 0].tolist() == [0, 1, 16, 17] and bins[:, 1].tolist() == [0, 0, 3, 5] and bins[:, 2].tolist() == [0, 25, 3, 26]
    assert all(bins[:, j].max() < S.bins_of(n) for j, n in enumerate(["score", "state", "lender"]))


def test_every_input_has_bins_even_the_two_the_scorecard_leaves_out():
    assert set(S.BINS) == set(F.FEATURES) - {"state", "lender"} and set(F.FEATURES) - set(S.FULL) == {"months_left", "vehicle_type"}
    x = np.full((6, len(F.FEATURES)), np.nan, np.float32)
    x[:, F.AT["vehicle_type"]], x[:, F.AT["months_left"]] = [1, 2, 3, 4, np.nan, 1], [12, 25, 48, 73, 80, np.nan]
    bins = S.cut(x, ["vehicle_type", "months_left"])
    assert bins[:, 0].tolist() == [0, 1, 2, 3, 4, 0] and bins[:, 1].tolist() == [0, 1, 2, 6, 6, 7]


def test_bins_that_run_the_wrong_way_are_merged():
    values, weight = np.array([1.0, 2.0, 1.5, 3.0, 2.9]), np.array([1, 1, 3, 1, 1])
    assert S.pooled(values, weight, 1).tolist() == [0, 1, 1, 2, 2]
    assert S.pooled(-values, weight, -1).tolist() == [0, 1, 1, 2, 2] and S.pooled(np.array([1.0, 2.0, 3.0]), np.ones(3), 1).tolist() == [0, 1, 2]


def made_up(n: int = 30_000, seed: int = 5):
    """Loans whose risk rises with the rate and falls with the score, except for one odd rate bin."""
    rng = np.random.default_rng(seed)
    x = np.full((n, len(F.FEATURES)), np.nan, np.float32)
    x[:, F.AT["score"]], x[:, F.AT["rate"]] = rng.integers(450, 850, n), rng.uniform(0.02, 0.29, n)
    x[:, F.AT["state"]], x[:, F.AT["lender"]] = rng.integers(0, 51, n), rng.integers(0, 4, n)
    s = -3.2 - (x[:, F.AT["score"]] - 650) / 150 + 6 * (x[:, F.AT["rate"]] - 0.15) - 0.5 * ((x[:, F.AT["rate"]] > 0.2) & (x[:, F.AT["rate"]] < 0.22))
    periods, off, paid = np.zeros(n, int), np.zeros(n, bool), np.zeros(n, bool)
    for t in range(8):
        alive = (periods == t) & ~off & ~paid
        u = rng.random(n)
        periods[alive] = t + 1
        off |= alive & (u < 1 / (1 + np.exp(-s)))
        paid |= alive & (u > 0.95)
    return x, periods, off, paid


def test_the_scorecard_finds_the_direction_and_scores_a_new_lender():
    x, periods, off, paid = made_up()
    m = S.Scorecard(["score", "rate", "state", "lender"]).fit(x, periods, off, paid)
    beta = m.off[1]
    score, rate = beta[m.level[0, :17]], beta[m.level[1, :14]]
    assert (np.diff(score) <= 1e-9).all() and (np.diff(rate) >= -1e-9).all() and rate[9] == rate[8]       # the odd bin was merged
    new = x[:1].copy()
    new[0, F.AT["lender"]] = 9
    old = np.repeat(x[:1], 4, 0)
    old[:, F.AT["lender"]] = range(4)
    a, b = m.chances(new, 8)[0][0], m.chances(old, 8)[0]
    assert b.min(0)[3] <= a[3] <= b.max(0)[3]


def test_boosting_gives_back_the_chances_it_was_shown():
    """Rows are sampled and weighted, and the predicted chances still match how often it happened."""
    x, periods, off, paid = made_up()
    m = B.Boosted(["score", "rate", "state", "lender"], dict(num_leaves=15, min_data_in_leaf=200), 60, threads=2)
    B.EVENT_ROWS, kept = 2000, B.EVENT_ROWS
    i, t, y, w = B.rows(periods, off, np.random.default_rng(0), limits=(2000, 20_000))
    assert w[y].sum() == pytest.approx(off.sum(), rel=0.05) and w[~y].sum() == pytest.approx(periods.sum() - off.sum(), rel=0.05)
    B.EVENT_ROWS = kept
    m.fit(x, periods, off, paid)
    c, p = m.chances(x, 8)
    seen = np.arange(8) < periods[:, None]
    assert c[seen].sum() == pytest.approx(off.sum(), rel=0.03) and p[seen].sum() == pytest.approx(paid.sum(), rel=0.03)


def test_rows_for_checking_start_where_the_training_stopped():
    periods, first = np.array([3, 5, 2, 4]), np.array([1, 5, 0, 2])
    i, t, y, w = B.rows(periods, np.array([True, False, False, True]), np.random.default_rng(0), first=first)
    assert sorted(zip(i.tolist(), t.tolist(), y.tolist())) == [(0, 1, False), (0, 2, True), (2, 0, False), (2, 1, False), (3, 2, False), (3, 3, True)]


def test_only_reports_filed_before_the_day_are_known():
    filed = np.array([np.datetime64("2020-02-15"), np.datetime64("2020-03-15"), np.datetime64("2020-07-01")])
    ages = np.array([1, 2, 5])
    assert [F.age_known(filed, ages, d) for d in (dt.date(2020, 2, 15), dt.date(2020, 2, 16), dt.date(2020, 7, 1), dt.date(2020, 7, 2))] == [0, 1, 2, 5]


def test_a_loan_sold_twice_is_marked_the_second_time():
    seen = F.seen_before(np.array([7, 8, 7, 9, 7, 8], np.uint64), np.array([2, 1, 0, 1, 1, 1]))
    assert seen.tolist() == [True, False, False, False, True, False]                # twice in one deal is not twice sold


@pytest.mark.parametrize("how, end_month, last_month, event, age, why", [
    ("OPEN", 12, 12, F.NONE, 13, "still there"), ("CHARGED_OFF", 5, 9, F.CHARGED_OFF, 6, "dated by its loss"), ("PAID_OFF", 5, 5, F.PAID_OFF, 6, "dated by its payoff"),
    ("REMOVED", 5, 5, F.NONE, 5, "bought back in month 5, so last seen open in month 4"), ("REMOVED", 1, 1, F.NONE, 0, "gone before the first report"),
    ("REMOVED", 12, 12, F.NONE, 13, "taken out as the deal was called: open to the end, as in the returns"),
    ("UNEXPLAINED", 5, 5, F.NONE, 6, "its last record shows it open"), ("UNEXPLAINED", 1, 0, F.NONE, 0, "never in a monthly file")])
def test_how_long_a_loan_was_followed(how, end_month, last_month, event, age, why):
    """A deal of 12 months whose first covers two, so month 1 ends at age 2."""
    from alf.ingest import rules as R
    got = F.outcome(np.array([getattr(R, how)]), np.array([end_month]), np.array([last_month]), 12, 2)
    assert (int(got[0][0]), int(got[1][0])) == (event, age), why


def test_a_loan_that_left_the_count_is_not_a_good_loan():
    event, age = np.array([1, 1, 2, 0, 0]), np.array([24, 25, 10, 24, 12])
    bad, known = F.label(event, age, 24)
    assert bad.tolist() == [True, False, False, False, False] and known.tolist() == [True, True, True, True, False]
