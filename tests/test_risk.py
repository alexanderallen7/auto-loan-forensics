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


# What a model may know about a loan ------------------------------------------------------------------

@pytest.fixture
def as_read(tmp_path, monkeypatch):
    """Loans as they are stored, each one a change to a plain loan, read back the way every model reads them."""
    import pandas as pd
    monkeypatch.setattr(F.R, "LOANS", tmp_path)

    def read(*changes: dict, known_at_sale: float = 1.0, known_filed: str | None = "2024-06-10") -> dict[str, np.ndarray]:
        plain = dict(rate=90_000, score=700, score_type="FICO", amount=20_000_00, term=72, made_month=2024 * 12 + 2, opening_balance=19_000_00, launch_balance=19_100_00,
                     launch_days_late=12, days_late_0=12, months_left_0=69, pti=100_000, vehicle_value=21_000_00, new_used=2, model_year=2021, co_borrower=0, income_check=3,
                     job_check=2, state="TX", subvented=1, vehicle_type=1, ending=0, end_month=24, last_month=24, total_chargeoff=0, in_launch_file=True, last_balance=1_00, last_days_late=95)
        rows = pd.DataFrame([{"loan": i, **plain, **c} for i, c in enumerate(changes)])
        for whole in ("launch_balance", "launch_days_late", "months_left_0"):
            rows[whole] = rows[whole].astype("Int64")
        rows.to_parquet(tmp_path / "carvana-2024-p2.parquet")
        monkeypatch.setattr(F.R, "notes_of", lambda deal: {"known_at_sale": known_at_sale, "known_filed": known_filed, "sale": "2024-06-12", "months": 24})
        got = F.load("carvana-2024-p2", 0, 1, dt.date(2024, 5, 31))
        return {**{name: got.x[:, F.AT[name]] for name in ("days_late", "months_left", "left_share")}, "owed": got.owed, "opening": got.opening, "loan": got.loan}
    return read


def test_months_left_of_zero_on_a_loan_that_owes_money_is_a_blank(as_read):
    """Carvana 2024-P2's file wrote 0 for every loan, and its forecast loss came out as nothing."""
    got = as_read({}, {"months_left_0": 0}, {"months_left_0": None})
    assert got["months_left"].tolist() == [69, 70, 70]                       # 72 months, made two months before the cutoff


def test_what_the_file_at_the_sale_left_blank_is_not_filled_from_a_later_one(as_read):
    """Its days late and some of its balances were first filed two months after the sale."""
    got = as_read({}, {"launch_days_late": None, "days_late_0": 45}, {"launch_balance": None}, {"launch_balance": 0})
    assert got["days_late"].tolist() == [12, 0, 12, 12]
    assert got["left_share"] == pytest.approx([0.955, 0.955, 1.0, 1.0])       # a new loan still owes what was borrowed


def test_a_loan_first_seen_after_the_sale_is_not_scored(as_read):
    assert as_read({}, {"in_launch_file": False}, {})["loan"].tolist() == [0, 2]


@pytest.mark.parametrize("filed", ["2024-06-13", None], ids=["filed the day after the sale", "no day on record"])
def test_loans_are_not_read_from_a_file_that_came_out_after_the_sale(as_read, filed):
    with pytest.raises(ValueError, match="carvana-2024-p2"):
        as_read({}, known_filed=filed)
    assert as_read({}, known_filed="2024-06-12")["loan"].tolist() == [0]                # filed on the day of the sale is in time


def test_a_deal_with_no_file_by_the_sale_is_only_ever_history(as_read):
    """Models learn from such a deal and are never tested on it, so its first files will do."""
    got = as_read({"launch_days_late": None, "launch_balance": None, "days_late_0": 45, "in_launch_file": False}, known_at_sale=0.0)
    assert got["days_late"].tolist() == [45] and got["left_share"] == pytest.approx([0.95])


def test_what_a_loan_owed_at_the_sale_is_not_read_from_a_later_file(as_read):
    got = as_read({}, {"launch_balance": None}, {"opening_balance": 1_00})
    assert got["owed"] == pytest.approx([19_100, 20_000, 19_100], rel=1e-6) and got["opening"].tolist() == [19_000, 19_000, 1]


def test_charge_offs_are_read_with_the_age_they_were_filed_for(tmp_path, monkeypatch):
    import pandas as pd
    monkeypatch.setattr(F.R, "MONTHS", tmp_path)
    pd.DataFrame([(0, 3, 0), (4, 2, 900_00), (4, 7, -400_00), (5, 2, 100_00), (9, 6, 250_00)], columns=["loan", "month", "chargeoff"]).to_parquet(tmp_path / "d.parquet")
    row, age, dollars = F.written_off("d", np.array([0, 4, 9]), 2)            # loan 5 is not in the sample
    assert row.tolist() == [1, 1, 2] and age.tolist() == [3, 8, 7] and dollars.tolist() == [900, -400, 250]


def test_the_loss_factor_counts_only_what_was_written_off_by_then():
    """GM Financial took back some charge-offs years later. A model fit before that cannot know."""
    import pandas as pd

    from alf.risk import study as T
    n = 600
    x = np.full((n, len(F.FEATURES)), np.nan, np.float32)
    for name, value in dict(rate=0.1, amount=10_000, left_share=1, months_left=60, lender=3).items():
        x[:, F.AT[name]] = value
    loans = F.Loans(deal=np.zeros(n, np.int16), loan=np.arange(n), x=x, event=np.full(n, F.CHARGED_OFF, np.int8), age=np.full(n, 10, np.int16), opening=np.full(n, 10_000.0), id=np.arange(n))
    public = [(np.array(["2019-06-15", "2022-06-15"], "datetime64[D]"), np.array([12, 48]))]
    row, age, dollars = np.tile(np.arange(n), 2), np.repeat([10, 30], n), np.repeat([6_000.0, -3_000.0], n)
    pool = T.Pool(pd.DataFrame({"sold": [dt.date(2018, 6, 1)]}), public, loans, (row, age, dollars))

    def factor(day):
        periods, off, _ = T.history(pool, day)
        return T.balance_factor(pool, periods, off, day)
    before, after = factor(dt.date(2020, 1, 1)), factor(dt.date(2023, 1, 1))
    assert set(before) == {-1, 3} and before[-1] == before[3] == pytest.approx(2 * after[3])


@pytest.fixture
def two_deals():
    """Two deals sold a year apart, one filed for every month, and a loan going bad or paying off somewhere in 40 months."""
    from alf.risk import study as T
    rng = np.random.default_rng(12)
    n, sold = 4_000, [dt.date(2018, 1, 10), dt.date(2019, 1, 10)]
    filed = [np.array([np.datetime64(s) + np.timedelta64(int(30.4 * a + 15), "D") for a in range(1, 41)], "datetime64[D]") for s in sold]
    x = np.full((n, len(F.FEATURES)), 1.0, np.float32)
    x[:, F.AT["score"]], x[:, F.AT["rate"]], x[:, F.AT["lender"]] = rng.integers(500, 800, n), rng.uniform(0.03, 0.25, n), 3
    loans = F.Loans(deal=np.repeat([0, 1], n // 2).astype(np.int16), loan=np.arange(n), x=x, event=rng.integers(0, 3, n).astype(np.int8), age=rng.integers(1, 41, n).astype(np.int16), opening=np.full(n, 1e4), id=np.arange(n))
    pool = lambda loans: T.Pool(__import__("pandas").DataFrame({"sold": sold}), [(f, np.arange(1, 41)) for f in filed], loans, tuple(np.zeros((3, 0))))

    def rewritten(day: dt.date) -> T.Pool:
        """The same deals with every ending that was filed on the day or after it moved, and turned around."""
        came_out = np.array([filed[d][a - 1] for d, a in zip(loans.deal, loans.age)])
        later = came_out >= np.datetime64(day)
        assert 200 < later.sum() < n - 200
        return pool(F.Loans(**{**loans.__dict__, "event": np.where(later, 2 - loans.event, loans.event).astype(np.int8), "age": np.where(later, 40, loans.age).astype(np.int16)}))
    return pool(loans), rewritten


def test_a_refit_learns_nothing_from_what_was_filed_after_its_day(two_deals):
    from alf.risk import study as T
    pool, rewritten = two_deals
    for day in (dt.date(2019, 7, 1), dt.date(2020, 1, 1)):
        for a, b in zip(T.history(pool, day), T.history(rewritten(day), day)):
            assert np.array_equal(a, b)


def test_the_check_before_every_refit_finds_a_later_filing(two_deals):
    """It reads the day of the newest file behind the periods the models are given, so it fails when they are given too many."""
    from alf.risk import study as T
    pool, _ = two_deals
    day = dt.date(2019, 7, 1)
    right, wrong = T.history(pool, day)[0], T.history(pool, dt.date(2019, 10, 1))[0]
    assert T.newest_file(pool, right, day) < np.datetime64(day)
    with pytest.raises(ValueError, match="2019-07-01"):
        T.newest_file(pool, wrong, day)


def test_the_settings_are_picked_on_what_was_public_before_the_first_refit(two_deals, monkeypatch):
    from alf.risk import study as T
    pool, rewritten = two_deals
    given = []
    monkeypatch.setattr(T, "choose", lambda x, before, after, event, names, threads: given.append((*before, after, event)) or ({"leaves": 1}, 1, []))
    T.settings(pool), T.settings(rewritten(T.refits()[0]))
    a, b = given
    read = a[3] > a[0]                                               # the periods the settings are scored on
    assert read.any() and all(np.array_equal(p, q) for p, q in zip(a[:4], b[:4])) and np.array_equal(a[4][read], b[4][read])


def by_rate(x, periods):
    """A model that reads nothing but the rate."""
    return np.tile(x[:, [F.AT["rate"]]] / 6, periods), np.full((len(x), periods), 0.03, np.float32)


def test_a_deal_is_scored_on_all_its_loans_and_on_the_unsubsidized_ones(monkeypatch):
    """A lender sets a subsidized rate to sell cars, so what the rate says about risk is judged without those loans too."""
    from types import SimpleNamespace

    from alf.risk import study as T
    rng = np.random.default_rng(3)
    n = 3_000
    x = np.full((n, len(F.FEATURES)), np.nan, np.float32)
    for name, values in dict(rate=rng.uniform(0.03, 0.25, n), amount=np.full(n, 2e4), left_share=np.ones(n), months_left=np.full(n, 60), lender=np.zeros(n), subsidized=np.r_[np.ones(n // 3), np.zeros(n - n // 3)]).items():
        x[:, F.AT[name]] = values
    plain = x[:, F.AT["subsidized"]] == 0
    event = np.where(rng.random(n) < np.where(plain, x[:, F.AT["rate"]] * 2, 0.2), F.CHARGED_OFF, 0).astype(np.int8)
    event[-20:] = 0                                              # bought back after 12 months: what would have become of them isn't known
    age = np.where((event == F.CHARGED_OFF) | (np.arange(n) >= n - 20), 12, 40).astype(np.int16)
    loans = F.Loans(np.zeros(n, np.int16), np.arange(n), x, event, age, np.full(n, 2e4, np.float32), np.arange(n))
    monkeypatch.setattr(T.F, "load", lambda *a, **k: loans)
    rows = T.test_deal({"rate": SimpleNamespace(chances=by_rate)}, SimpleNamespace(deal="ally-2020-1", first_months=1, cutoff=dt.date(2020, 1, 31), age=30), np.arange(10), {-1: 1.0})[0]
    got = {r["part"]: r for r in rows}
    assert [r["horizon"] for r in rows] == [24, 24] and got["all"]["loans"] == n - 10 - 20 and got["unsubsidized"]["loans"] == plain.sum() - 20
    assert got["all"]["left_out"] == got["unsubsidized"]["left_out"] == 20
    bad, plain[-20:] = event == F.CHARGED_OFF, False
    assert got["all"]["auc"] == pytest.approx(M.auc(bad[10:-20], x[10:-20, F.AT["rate"]])) and got["unsubsidized"]["auc"] == pytest.approx(M.auc(bad[plain], x[plain, F.AT["rate"]]))
    assert got["unsubsidized"]["auc"] > got["all"]["auc"] + 0.03 and got["unsubsidized"]["bad"] == bad[plain].sum()


def test_the_score_on_training_loans_uses_only_what_was_out_by_the_day(two_deals):
    """By July 2020 the first deal has 24 months out and the second doesn't."""
    from types import SimpleNamespace

    from alf.risk import study as T
    pool, rewritten = two_deals
    day, models = dt.date(2020, 7, 1), {"rate": SimpleNamespace(chances=by_rate)}
    got = T.learned(models, pool, day)
    assert got == T.learned(models, rewritten(day), day) and got["deals"] == 1 and got["loans"] < 2_000
    bad, known = F.label(pool.loans.event, pool.loans.age, 24)
    first = known & (pool.loans.deal == 0)
    assert got["loans"] == first.sum() and got["auc"]["rate"] == pytest.approx(M.auc(bad[first], pool.loans.x[first, F.AT["rate"]]))
    assert T.learned(models, pool, dt.date(2019, 7, 1)) == {"deals": 0, "loans": 0, "auc": {"rate": None}}


def test_a_forecast_made_at_the_sale_is_the_same_whatever_was_filed_after_it(monkeypatch):
    """The balances at the cutoff come out in the first monthly file, which can be filed weeks after the sale."""
    from types import SimpleNamespace

    from alf.risk import study as T
    n = 400
    rng = np.random.default_rng(8)
    x = np.full((n, len(F.FEATURES)), np.nan, np.float32)
    for name, values in dict(rate=rng.uniform(0.03, 0.25, n), amount=rng.uniform(8e3, 5e4, n), left_share=rng.uniform(0.5, 1, n), months_left=rng.integers(12, 73, n), lender=np.zeros(n)).items():
        x[:, F.AT[name]] = values
    risky = SimpleNamespace(chances=lambda x, periods: (np.tile(x[:, [F.AT["rate"]]] / 6, periods), np.full((len(x), periods), 0.03, np.float32)))
    deal = SimpleNamespace(deal="ally-2020-1", first_months=1, cutoff=dt.date(2020, 1, 31), age=40)

    def curve(opening):
        monkeypatch.setattr(T.F, "load", lambda *a, **k: F.Loans(np.zeros(n, np.int16), np.arange(n), x, np.zeros(n, np.int8), np.full(n, 40, np.int16), opening.astype(np.float32), np.arange(n)))
        return T.test_deal({"boosted": risky}, deal, None, {-1: 1.0})[1][0]["gross"]
    assert curve(np.ones(n)) == curve(rng.uniform(1, 5e4, n))
