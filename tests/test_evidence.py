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
    info = pd.DataFrame({"deal": [f"d{i}" for i in range(deals)], "sale_year": ([2020] * 3 + [2021] * 3)[:deals]})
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


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """Scores of all six models on six deals of three lenders, stored the way the study stores them. Prime deals of Lender A and B, where a
    subsidized rate says nothing about the borrower, and subprime ones of Lender C, where no rate is subsidized."""
    from alf import cubes
    from alf.risk import study as T
    rng = np.random.default_rng(6)
    monkeypatch.setattr(T, "OUT", tmp_path / "models")
    monkeypatch.setattr(cubes, "OUT", tmp_path / "cubes")
    (tmp_path / "models").mkdir(), (tmp_path / "cubes" / "cash_rate_score").mkdir(parents=True)
    noise = dict(score=1.2, rate=0.8, scorecard=0.5, boosted=0.3, scorecard_no_rate=0.6, boosted_no_rate=0.4)
    rows, raw, info = [], {}, []
    for i, (lender, group) in enumerate([("a", "prime"), ("a", "prime"), ("b", "prime"), ("b", "prime"), ("c", "subprime"), ("c", "subprime")]):
        deal, n = f"{lender}-{i}", 3_000
        risk = rng.normal(-3.0 if group == "prime" else -1.6, 1.0, n)
        y, cheap = rng.random(n) < 1 / (1 + np.exp(-risk)), (np.arange(n) % 2 == 0) & (group == "prime")
        for name in E.MODELS:
            seen = np.where(cheap & (name == "rate"), -3.0, risk) + rng.normal(0, noise[name], n)
            p = 1 / (1 + np.exp(-seen))
            raw[name, deal] = (y, p, cheap)
            for horizon in (24, 36):
                rows += [{"deal": deal, "model": name, "horizon": horizon, "part": part, "left_out": 40 if part == "all" else 10, **S.measure(y[use], p[use])} for part, use in (("all", np.ones(n, bool)), ("unsubsidized", ~cheap))]
        info.append(dict(deal=deal, lender=lender, lender_name=f"Lender {lender.upper()}", credit_group=group, sale_year=2020 + i // 4, sold=dt.date(2020 + i // 4, 3, 1), first_months=2, reconciles=True))
        pd.DataFrame([dict(month=m, bought_late_loans=k) for m, k in ((5, 6), (23, 4), (24, 9))]).to_parquet(tmp_path / "cubes" / "cash_rate_score" / f"{deal}.parquet")
    pd.DataFrame([{**r, **{k: r[k].tolist() for k in ("hist_bad", "hist_good", "hist_sum")}} for r in rows]).to_parquet(tmp_path / "models" / "scores_2020-01-01.parquet")
    return pd.DataFrame(info), raw


def test_the_tables_of_question_two(stored, tmp_path):
    from alf.results import Results
    deals, raw = stored
    res = Results(tmp_path / "r.json")
    E.compare(res, deals, draws=50)
    alone = {k: S.auc(y, p) for k, (y, p, _) in raw.items()}
    bad = {d: raw["boosted", d][0].sum() for d in deals.deal}
    # By lender, by credit group, and for a bad loan picked at random, where the subprime deals count for more.
    assert res.value("model.24.lender.Lender_C.boosted.auc") == pytest.approx(np.mean([alone["boosted", d] for d in ("c-4", "c-5")])) and res.value("model.24.lender.Lender_C.deals") == 2
    assert res.value("model.24.boosted.auc_by_bad") == pytest.approx(np.average([alone["boosted", d] for d in deals.deal], weights=list(bad.values())))
    assert res.value("model.24.group.subprime.share_of_bad") == pytest.approx((bad["c-4"] + bad["c-5"]) / sum(bad.values()))
    # Whole lenders redrawn: a wider interval beside the usual one.
    low, high = (res.value(f"model.24.rate_vs_score.auc_by_lender_{x}") for x in ("low", "high"))
    assert low <= res.value("model.24.rate_vs_score.auc") <= high
    # Loans bought back before they were 24 months in have no answer. The first month is two months long here, so file 5 is inside that and file 23 isn't.
    assert (res.value("model.24.left_out"), res.value("model.24.left_out_late")) == (6 * 40, 6 * 6) and res.value("model.24.left_out_share") == pytest.approx(240 / sum(bad.values()))


def test_the_rate_is_judged_against_the_score_without_subsidized_loans(stored, tmp_path):
    """With subsidized loans in, the rate looks worse than the score in prime deals. Without them it is better in both kinds."""
    from alf.results import Results
    deals, raw = stored
    res = Results(tmp_path / "r.json")
    out = E.unsubsidized(res, deals, draws=200)
    plain = {(m, d): S.auc(y[~cheap], p[~cheap]) for (m, d), (y, p, cheap) in raw.items()}
    prime, sub = list(deals.deal[:4]), list(deals.deal[4:])
    mean = lambda m, some: np.mean([plain[m, d] for d in some])
    key = "model.unsubsidized.24"
    assert all(res.text(f"{key}.{group}{m}.auc_words") == f"{res.value(f'{key}.{group}{m}.auc'):.0%}" for m in ("score", "rate", "boosted") for group in ("", "subprime."))
    assert res.value(f"{key}.rate_vs_score") == pytest.approx(mean("rate", prime + sub) - mean("score", prime + sub)) and res.value(f"{key}.rate.auc") == pytest.approx(mean("rate", prime + sub))
    assert res.value(f"{key}.prime.rate_vs_score") == pytest.approx(mean("rate", prime) - mean("score", prime)) and res.value(f"{key}.subprime.rate_vs_score") == pytest.approx(mean("rate", sub) - mean("score", sub))
    assert res.value(f"{key}.prime.all_loans.rate_vs_score") < 0 < res.value(f"{key}.prime.rate_vs_score")
    assert res.value(f"{key}.prime.deals") == 4 and res.value(f"{key}.by_lender_low") <= res.value(f"{key}.rate_vs_score") <= res.value(f"{key}.by_lender_high")
    assert res.value(f"{key}.lenders") == 3 and res.value(f"{key}.lenders_score") == 0 and res.text(f"{key}.lenders_score_names") == "none"
    assert out["groups"]["prime"]["rate_vs_score"] == res.value(f"{key}.prime.rate_vs_score")


def small_pool(sold, scores, months=30, per=4_000):
    """Deals of 4,000 loans that differ only in their credit scores."""
    from alf.risk import study as T
    rng, D = np.random.default_rng(2), len(sold)
    x = np.full((D * per, len(F.FEATURES)), np.nan, np.float32)
    deal = np.repeat(np.arange(D), per)
    x[:, F.AT["score"]], x[:, F.AT["rate"]], x[:, F.AT["state"]] = rng.normal(np.asarray(scores, float)[deal], 40), rng.uniform(0.02, 0.2, len(deal)), rng.integers(0, 51, len(deal))
    loans = F.Loans(deal=deal.astype(np.int16), loan=np.tile(np.arange(per), D), x=x, event=np.zeros(len(deal), np.int8), age=np.full(len(deal), months, np.int16), opening=np.ones(len(deal)), id=np.arange(len(deal)))
    filed = [(np.array([np.datetime64(s) + np.timedelta64(int(30.4 * a + 15), "D") for a in range(1, months + 1)], "datetime64[D]"), np.arange(1, months + 1)) for s in sold]
    deals = pd.DataFrame({"deal": [f"d{i}" for i in range(D)], "sold": sold, "lender": ["a", "a", "b", "a"][:D], "lender_name": ["Lender A", "Lender A", "Lender B", "Lender A"][:D], "public_at_sale": True, "age": months, "reconciles": True})
    return T.Pool(deals, filed, loans, tuple(np.zeros((3, 0))))


def test_how_far_the_inputs_moved_between_the_fit_and_the_deals_scored(tmp_path):
    """The 2020 deals look like the ones before them. The deal sold in early 2021 has scores 80 points lower."""
    from alf.results import Results
    pool = small_pool([dt.date(2018, 6, 1), dt.date(2019, 3, 1), dt.date(2020, 2, 1), dt.date(2021, 2, 1)], [700, 700, 700, 620])
    res = Results(tmp_path / "r.json")
    out = E.drift(res, pool)
    score = out["inputs"]["score"]
    assert score["by_refit"]["2020-01-01"] < 0.02 and score["by_refit"]["2021-01-01"] > 1 and set(score["by_refit"]) == {"2020-01-01", "2021-01-01"}
    assert max(out["inputs"]["rate"]["by_refit"].values()) < 0.02 and max(out["inputs"]["state"]["by_refit"].values()) < 0.05
    assert res.value("model.drift.score.average") == pytest.approx(np.mean(list(score["by_refit"].values()))) and res.value("model.drift.score.most") == pytest.approx(score["by_refit"]["2021-01-01"])
    assert res.text("model.drift.names") == "Credit score" and res.value("model.drift.count") == 1 and "model.drift.lender.average" not in res.entries


def test_lenders_the_models_had_never_seen_are_scored_apart(tmp_path):
    """Lender B's first deal is in the test half-year itself. Lender A had two before it."""
    from alf.results import Results
    pool = small_pool([dt.date(2018, 6, 1), dt.date(2019, 3, 1), dt.date(2020, 2, 1), dt.date(2020, 3, 1)], [700] * 4)
    b, _ = made_up_board(2)
    b.models, b.deals = ["boosted", "rate"], pool.deals.iloc[[2, 3]].reset_index(drop=True)
    res = Results(tmp_path / "r.json")
    E.newcomers(res, b, pool)
    assert res.value("model.24.new_lenders.deals") == 1 and res.text("model.24.new_lenders.names") == "Lender B" and res.value("model.24.new_lenders.boosted.auc") == pytest.approx(b.auc[0, 0])
    assert res.value("model.24.new_lenders.actual") == pytest.approx(b.bad[0] / b.loans[0]) and res.value("model.24.new_lenders.boosted.expected") == pytest.approx(b.expected[0, 0] / b.loans[0])


def test_training_loans_are_set_beside_test_loans(tmp_path, monkeypatch):
    """Two refits. The second one's test deals are the last three."""
    import json

    from alf.results import Results
    from alf.risk import study as T
    monkeypatch.setattr(T, "OUT", tmp_path)
    for day, auc in (("2020-01-01", 0.90), ("2020-07-01", 0.86), ("2021-01-01", 0.99)):
        (tmp_path / f"model_{day}.json").write_text(json.dumps({"day": day, "learned": {"deals": 5, "loans": 9_000, "auc": {"good": auc, "poor": 0.5}}}), encoding="utf-8")
    b, _ = made_up_board()
    b.deals["sold"] = [dt.date(2020, 2, 1)] * 3 + [dt.date(2020, 9, 1)] * 3
    res = Results(tmp_path / "r.json")
    E.trained(res, b)
    assert res.value("model.trained.good.auc") == pytest.approx(0.88) and res.value("model.trained.good.test_auc") == pytest.approx((b.auc[0, :3].mean() + b.auc[0, 3:].mean()) / 2)
    assert res.value("model.trained.good.gap") == pytest.approx(0.88 - res.value("model.trained.good.test_auc")) and res.value("model.trained.refits") == 2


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
    loans = F.Loans(deal=deal.astype(np.int16), loan=np.tile(np.arange(per), 6), x=x, event=np.zeros(n), age=np.zeros(n), opening=np.ones(n), id=np.arange(n))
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
