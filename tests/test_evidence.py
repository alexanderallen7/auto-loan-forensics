"""The tables of question 2, on scores and loans whose answer is known in advance."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from alf.risk import evidence as E, frame as F, score as S


def made_up_board(deals: int = 6, seed: int = 4) -> tuple[E.Board, list]:
    rng = np.random.default_rng(seed)
    raw, parts = [], {m: [] for m in ("good", "poor")}
    for _ in range(deals):
        p = rng.beta(1, 6, 3000)
        y = rng.random(3000) < p
        raw.append((y, p))
        parts["good"].append(S.measure(y, p))
        parts["poor"].append(S.measure(y, rng.permutation(p)))
    wide = lambda k: np.array([[r[k] for r in parts[m]] for m in parts], float)
    info = pd.DataFrame({"deal": [f"d{i}" for i in range(deals)], "sale_year": [2020] * 3 + [2021] * 3})
    return E.Board(24, ["good", "poor"], info, wide("loans")[0], wide("bad")[0], wide("auc"), wide("log_loss"), wide("brier"), wide("expected"),
                   wide("hist_bad"), wide("hist_good"), wide("hist_sum")), raw


def test_scores_add_up_across_deals_and_redraws():
    from sklearn.metrics import log_loss, roc_auc_score
    b, raw = made_up_board()
    now = E.metrics(b)
    y, p = np.concatenate([r[0] for r in raw]), np.concatenate([r[1] for r in raw])
    assert now["auc"][0, 0] == pytest.approx(np.mean([roc_auc_score(*r) for r in raw]))
    assert now["log_loss"][0, 0] == pytest.approx(log_loss(y, np.clip(p, 1e-6, 1)), rel=1e-6) and now["pooled_auc"][0, 0] == pytest.approx(roc_auc_score(y, p), abs=2e-3)
    assert abs(now["auc"][1, 0] - 0.5) < 0.03
    # Drawing deal 0 twice and deal 1 once is the same as scoring those three pools.
    twice = E.metrics(b, np.array([[2, 1, 0, 0, 0, 0]]))
    assert twice["auc"][0, 0] == pytest.approx((2 * b.auc[0, 0] + b.auc[0, 1]) / 3)
    assert twice["actual"][0, 0] == pytest.approx((2 * raw[0][0].sum() + raw[1][0].sum()) / 9000)


def test_a_deal_too_small_for_its_own_auc_is_left_out_of_the_average():
    b, _ = made_up_board()
    b.auc[:, 2] = np.nan
    assert E.metrics(b)["auc"][0, 0] == pytest.approx(np.delete(b.auc[0], 2).mean())


def test_the_rate_gap_finds_what_the_file_does_not_show():
    """A lender charges by score, by the market that month, and by something no field shows."""
    rng = np.random.default_rng(1)
    n, per = 12_000, 2000
    x = np.full((n, len(F.FEATURES)), 1.0, np.float32)
    deal = np.repeat(np.arange(6), per)
    score, hidden = rng.integers(500, 700, n), rng.normal(0, 0.02, n)
    x[:, F.AT["score"]], x[:, F.AT["since_made"]], x[:, F.AT["subsidized"]], x[:, F.AT["state"]] = score, rng.integers(0, 6, n), 0, rng.integers(0, 50, n)
    x[:, F.AT["rate"]] = 0.15 - (score - 600) * 0.0004 + hidden + 0.01 * deal
    x[:50, F.AT["subsidized"]] = 1
    loans = F.Loans(deal=deal.astype(np.int16), loan=np.tile(np.arange(per), 6), x=x, event=np.zeros(n), age=np.zeros(n), opening=np.ones(n), lost=np.zeros(n), id=np.arange(n))
    deals = pd.DataFrame({"deal": [f"a-{i}" for i in range(6)], "lender": ["a"] * 6, "cutoff": [dt.date(2020 + i, 1, 31) for i in range(6)]})
    gap = E.rate_gap(loans, deals, threads=2)
    assert np.isnan(gap[:50]).all() and np.isfinite(gap[50:]).all()
    inside = [np.corrcoef(gap[(deal == d) & np.isfinite(gap)], hidden[(deal == d) & np.isfinite(gap)])[0, 1] for d in range(6)]
    assert min(inside) > 0.85                      # rates also drift from deal to deal, which blurs it a little
    two = deals.assign(lender=["a", "a", "b", "b", "b", "b"])
    assert np.isnan(E.rate_gap(loans, two, threads=2)[deal < 2]).all()                    # two deals are too few


def test_the_dollars_leave_subsidized_loans_out(tmp_path, monkeypatch):
    """Four thousand loans in each fifth at 15% a year, and a big subsidized group that never loses a dollar."""
    from alf import cubes, pricing
    from alf.results import Results
    from test_pricing_study import rows
    monkeypatch.setattr(cubes, "OUT", tmp_path)
    monkeypatch.setattr(pricing, "yields_at", lambda days: np.full(len(list(days)), 0.03))
    (tmp_path / "cash_rate_fifth").mkdir()
    made = [dict(r, fifth=k) for k in range(5) for r in rows(6, 1, 0, 0.15, 0.001 * (k + 1))] + [dict(r, fifth=k) for k in range(5) for r in rows(6, 1, 1, 0.15, 0.0, start=9e9)]
    pd.DataFrame(made).to_parquet(tmp_path / "cash_rate_fifth" / "d.parquet")
    deals = pd.DataFrame([dict(deal="d", lender="a", lender_name="Lender A", sale_year=2021, first_stretch=1.0, months=40, servicing_fee=0.01, recovery_scale=1.0, cutoff=dt.date(2021, 1, 31), age=40, ended=False, reconciles=True)])
    res = Results(tmp_path / "results.json")
    out = E.dollars(res, deals, draws=5)
    assert res.value("model.fifths.all_rates.loans") == 5 * 4000 and [b["band"] for b in out["bands"]] == ["14% to 16%", "all rates"]
    assert res.value("model.fifths.all_rates.fifth1.return") == pytest.approx(0.15 - 12 * 0.001, abs=1e-3) and res.value("model.fifths.all_rates.fifth5.return") == pytest.approx(0.15 - 12 * 0.005, abs=1e-3)
