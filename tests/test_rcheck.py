"""The independent check in R: what Python hands over, what R makes of it, and how the two are compared."""
from __future__ import annotations

import datetime as dt
import subprocess

import numpy as np
import pandas as pd
import pytest

from alf import config, groups, rcheck as C
from alf.results import Results
from alf.risk import frame as F, hazard, score, scorecard as S
from test_risk import made_up

needs_r = pytest.mark.skipif(C.rscript() is None, reason="needs R")
OPEN, CHARGED_OFF, PAID_OFF, REMOVED, UNEXPLAINED = range(5)
SOLD, BOUGHT_BACK, WRITTEN_OFF, PREPAID, NOT_GIVEN = 4, 8, 16, 2, 128


def test_outcomes_by_month_worked_by_hand():
    """Five loans. One is charged off in month 1, one pays off in month 2 and one was last seen then, one is charged off in month 3."""
    t = C.outcomes(np.array([1, 2, 0, 1, 0]), np.array([1, 2, 2, 3, 3]))
    assert t.age.tolist() == [1, 2, 3] and t.at_risk.tolist() == [5, 4, 2]
    assert t.charged_off.tolist() == pytest.approx([0.2, 0.2, 0.5])                   # 1/5, then half of the 0.6 still open in month 3
    assert t.paid_off.tolist() == pytest.approx([0, 0.2, 0.2]) and t.open.tolist() == pytest.approx([0.8, 0.6, 0.3])


def test_a_loan_last_seen_at_the_cutoff_was_never_at_risk():
    t = C.outcomes(np.array([0, 1]), np.array([0, 1]))
    assert t.at_risk.tolist() == [1] and t.charged_off.tolist() == [1.0]


# One loan for each way to leave a deal of six months: opening balance, next payment in its last record, its records, and what the plan says became of it.
# A record is month, balance, principal, charged off, bought back, days late, code.
PAYING = [(m, 1000 - 100 * m, 100, 0, 0, 0, 0) for m in range(1, 7)]
WAYS = {
    "still paying": (1000, 0, PAYING, (OPEN, 6)),
    "written off in month 3": (1000, 0, [*PAYING[:2], (3, 0, 0, 800, 0, 0, 0)], (CHARGED_OFF, 3)),
    "the code alone, with $500 owed": (600, 0, [(1, 500, 100, 0, 0, 95, 0), (2, 0, 0, 0, 0, 125, WRITTEN_OFF)], (CHARGED_OFF, 2)),
    "the code alone, with $50 owed": (150, 0, [(1, 50, 100, 0, 0, 0, 0), (2, 0, 50, 0, 0, 0, WRITTEN_OFF)], (PAID_OFF, 2)),
    "a few dollars forgiven at payoff": (300, 0, [(1, 200, 100, 0, 0, 0, 0), (2, 0, 188, 12, 0, 0, PREPAID)], (PAID_OFF, 2)),
    "two small losses that add up": (1000, 0, [(1, 900, 100, 0, 0, 0, 0), (2, 840, 0, 60, 0, 0, 0), (3, 780, 60, 0, 0, 0, 0), (4, 720, 0, 60, 0, 0, 0), (5, 620, 100, 0, 0, 0, 0), (6, 520, 100, 0, 0, 0, 0)],
                                     (CHARGED_OFF, 4)),
    "a payoff that bounced": (1000, 0, [(1, 900, 100, 0, 0, 0, 0), (2, 0, 900, 0, 0, 0, PREPAID), (3, 800, 0, 0, 0, 0, 0), (4, 700, 100, 0, 0, 0, 0), (5, 0, 700, 0, 0, 0, PREPAID)], (PAID_OFF, 5)),
    "marked as bought back and still there": (1000, 0, [(1, 900, 100, 0, 0, 0, BOUGHT_BACK), *PAYING[1:]], (OPEN, 6)),
    "bought back for good": (1000, 0, [*PAYING[:2], (3, 0, 0, 0, 800, 0, BOUGHT_BACK)], (REMOVED, 3)),
    "gone with nothing to show for it": (1000, 0, [*PAYING[:3], (4, 0, 0, 0, 0, 0, NOT_GIVEN)], (REMOVED, 4)),
    "gone with a quarter of it paid": (1000, 0, [*PAYING[:3], (4, 0, 175, 0, 0, 0, 0)], (REMOVED, 4)),
    "gone with three quarters of it paid": (1000, 0, [*PAYING[:3], (4, 0, 525, 0, 0, 0, 0)], (PAID_OFF, 4)),
    "paid off, then a payment taken back": (1000, 0, [*PAYING[:3], (4, 0, 700, 0, 0, 0, PREPAID), (5, 0, -150, 0, 0, 0, NOT_GIVEN)], (PAID_OFF, 4)),
    "bought back before month 1 ended": (1000, 0, [(1, 0, 0, 0, 1000, 0, BOUGHT_BACK)], (REMOVED, 1)),
    "first listed in month 2, with little owed": (1000, 0, [(2, 0, 90, 0, 0, 0, 0)], (PAID_OFF, 2)),
    "dropped with $5,000 to go": (5300, 0, [(1, 5200, 100, 0, 0, 0, 0), (2, 5100, 100, 0, 0, 31, 0), (3, 5000, 100, 0, 0, 59, 0)], (PAID_OFF, 4)),
    "dropped while 95 days late": (5300, 0, [(1, 5200, 100, 0, 0, 35, 0), (2, 5100, 100, 0, 0, 65, 0), (3, 5000, 100, 0, 0, 95, 0)], (UNEXPLAINED, 3)),
    "taken out in the deal's last month": (1000, 0, [*PAYING[:5], (6, 0, 0, 0, 500, 0, BOUGHT_BACK)], (OPEN, 6)),
    "written off, then back with a balance": (1000, 0, [(1, 900, 100, 0, 0, 0, 0), (2, 0, 0, 900, 0, 0, WRITTEN_OFF), (3, 0, 0, 0, 0, 0, WRITTEN_OFF), (4, 850, 0, -900, 0, 0, 0), (5, 750, 100, 0, 0, 0, 0),
                                                          (6, 650, 100, 0, 0, 0, 0)], (CHARGED_OFF, 2)),
    "in no monthly file": (1000, 0, [], (PAID_OFF, 1)),
    "in no monthly file and 61 days late at the sale": (1000, 61, [], (UNEXPLAINED, 0)),
}


def run_r(script: str, *args) -> str:
    done = subprocess.run([str(C.rscript()), "--vanilla", str(C.CODE / script), *map(str, args)], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    return done.stdout


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    """R's answer for a deal whose first period covered two months, so its ages run one ahead of its months."""
    folder = tmp_path_factory.mktemp("survival")
    records = [(i, *r) for i, (_, _, rows, _) in enumerate(WAYS.values()) for r in rows]
    cents = (2, 3, 4, 5)
    months = {name: np.array([r[k] * (100 if k in cents else 1) for r in records], np.int32) for k, name in enumerate(C.MONTH_COLUMNS)}
    loans = {"opening": np.array([w[0] * 100 for w in WAYS.values()], np.int32), "late": np.array([w[1] for w in WAYS.values()], np.int32),
             "score": np.resize(np.array([600, 700, 0], np.int32), len(WAYS))}
    C.write_columns(folder / "small.months.bin", months, C.MONTH_COLUMNS)
    C.write_columns(folder / "small.loans.bin", loans, C.LOAN_COLUMNS)
    pd.DataFrame([{"deal": "small", "loans": len(WAYS), "records": len(records), "months": 6, "first_months": 2}]).to_csv(folder / "deals.csv", index=False)
    run_r("survival.R", folder)
    return folder


@needs_r
@pytest.mark.parametrize("at, way", list(enumerate(WAYS)))
def test_r_follows_the_plans_words_on_how_a_loan_ended(small, at, way):
    got = C.read_columns(small / "small.endings.bin", ("ending", "month", "event", "age"))
    assert (got["ending"][at], got["month"][at]) == WAYS[way][3]


@needs_r
def test_r_counts_a_loan_as_open_up_to_its_last_record(small):
    got = C.read_columns(small / "small.endings.bin", ("ending", "month", "event", "age"))
    named = lambda way: (got["event"][list(WAYS).index(way)], got["age"][list(WAYS).index(way)])
    assert named("written off in month 3") == (1, 4) and named("a payoff that bounced") == (2, 6) and named("still paying") == (0, 7)
    assert named("bought back for good") == (0, 3)                         # open at the end of month 2
    assert named("bought back before month 1 ended") == (0, 0)             # last seen open at the cutoff
    assert named("dropped while 95 days late") == (0, 4) and named("dropped with $5,000 to go") == (2, 5)
    assert named("in no monthly file") == (2, 2) and named("in no monthly file and 61 days late at the sale") == (0, 0)


@needs_r
def test_rs_curves_are_the_ones_a_count_by_hand_gives(small):
    got = C.read_columns(small / "small.endings.bin", ("ending", "month", "event", "age"))
    curves = pd.read_csv(small / "curves.csv")
    assert set(curves.group) == {"all", "under 500", "500 to 539", "540 to 579", "580 to 619", "620 to 659", "660 to 699", "700 to 739", "740 to 779", "780 and up", "no score"} & set(curves.group) | {"all"}
    for name, some in (("all", slice(None)), ("600", slice(0, None, 3))):
        want = C.outcomes(got["event"][some], got["age"][some])
        mine = curves[curves.group == ("all" if name == "all" else "580 to 619")]
        assert mine.age.tolist() == want.age.tolist() and mine.at_risk.tolist() == want.at_risk.tolist()
        for c in ("charged_off", "paid_off", "open"):
            assert mine[c].to_numpy() == pytest.approx(want[c].to_numpy(), abs=1e-9)


GLM = """
source(file.path("{code}", "hazard.R"))
set.seed(4)
n <- 6000
a <- sample(3, n, TRUE); b <- sample(4, n, TRUE)
chance <- plogis(-2 + c(0, 0.6, -0.4)[a] + c(0, 0.3, 0.8, -0.5)[b])
when <- rgeom(n, chance) + 1L
periods <- pmin(when, 5L); event <- when <= 5L
column <- cbind(a, 3L + b)
fit <- fit_hazard(column, 7L, periods, event, pull = 1e-9)
long <- data.frame(a = rep(factor(a), periods), b = rep(factor(b), periods), period = factor(sequence(periods)))
long$y <- unlist(Map(function(p, e) c(rep(0, p - 1), e), periods, event))
reference <- coef(glm(y ~ 0 + period + a + b, binomial, long, epsilon = 1e-12))
mine <- c(fit$period + fit$bin[1] + fit$bin[4], fit$bin[2:3] - fit$bin[1], fit$bin[5:7] - fit$bin[4])
cat(max(abs(mine - reference)))
"""


@needs_r
def test_rs_fit_is_the_one_its_own_glm_finds(tmp_path):
    """With next to no pull, on two inputs whose weights can all be told apart."""
    (tmp_path / "glm.R").write_text(GLM.format(code=C.CODE.as_posix()), encoding="utf-8")
    done = subprocess.run([str(C.rscript()), "--vanilla", str(tmp_path / "glm.R")], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    assert float(done.stdout.split()[-1]) < 1e-6


NAMES = ["score", "rate", "state", "lender"]
DAY = dt.date(2020, 1, 1)


def as_loans(x, periods, off, paid) -> F.Loans:
    """Loans that ended in the last month of their last period."""
    n = len(x)
    return F.Loans(deal=np.zeros(n, np.int16), loan=np.arange(n, dtype=np.int32), x=x, event=np.where(off, 1, np.where(paid, 2, 0)).astype(np.int8), age=(3 * periods).astype(np.int16),
                   opening=np.ones(n, np.float32), lost=np.zeros(n, np.float32), id=np.arange(n, dtype=np.uint64))


@pytest.fixture(scope="module")
def card(tmp_path_factory):
    """R's scorecard on made-up loans, scored on a deal sold after them, some of it from a lender not seen before."""
    folder = tmp_path_factory.mktemp("scorecard")
    x, periods, off, paid = made_up()
    sample, later = as_loans(x, periods, off, paid), as_loans(*made_up(20_000, seed=9))
    later.x[:500, F.AT["lender"]] = 9
    later.x[500:600, F.AT["rate"]] = np.float32(0.06)                      # a rate on the line between two bins belongs above it
    fresh = np.arange(len(later)) % 10 > 0
    C.hand_over_sample(folder, NAMES, sample, [dt.date(2017, 1, 5)], [(np.array(["2019-12-20"], "datetime64[D]"), np.array([24]))])
    C.hand_over_test(folder, NAMES, "later-2020-1", later, fresh)
    pd.DataFrame([{"deal": "later-2020-1", "day": DAY, "age": 24, "loans": len(later)}]).to_csv(folder / "tests.csv", index=False)
    run_r("scorecard.R", folder, DAY)
    model = S.Scorecard(NAMES).fit(x, periods, off, paid)
    return folder, model, later, fresh


@needs_r
def test_rs_scorecard_gives_pythons_chances(card):
    folder, model, later, fresh = card
    by_end, _ = hazard.follow(*model.chances(later.x, 12), np.ones((len(later), 12), np.float32))
    mine = np.fromfile(folder / "later-2020-1.risk.bin", np.float32)
    assert len(mine) == len(later) and np.abs(mine - by_end[:, -1]).max() < 1e-5


@needs_r
def test_rs_weights_and_merged_bins_are_pythons(card):
    folder, model, *_ = card
    effects = pd.read_csv(folder / f"effects_{DAY}.csv")
    got = C.beside(effects, C.weights(model))
    assert set(got.input) == set(NAMES) and got.gap_off.abs().max() < 1e-4 and got.gap_paid.abs().max() < 1e-4
    rate = effects[(effects.input == "rate") & (effects.loan_periods > 0)].sort_values("bin")
    assert (np.diff(rate.off) >= -1e-9).all() and rate.joined.nunique() < len(rate)            # the odd bin was merged


@needs_r
def test_rs_scores_are_pythons(card):
    folder, _, later, fresh = card
    risk = np.fromfile(folder / "later-2020-1.risk.bin", np.float32)
    got = pd.read_csv(folder / f"scores_{DAY}.csv").set_index("horizon")
    assert list(got.index) == [24]                                         # the deal is 24 months old, so 36 can't be scored
    chance24 = np.fromfile(folder / "later-2020-1.risk24.bin", np.float32)
    bad, known = F.label(later.event, later.age, 24)
    want = score.measure(bad[known & fresh], chance24[known & fresh])
    assert got.loans[24] == want["loans"] and got.bad[24] == want["bad"] and got.auc[24] == pytest.approx(want["auc"], abs=1e-6)
    for k in ("log_loss", "brier", "expected"):
        assert got[k][24] == pytest.approx(want[k], rel=1e-5)
    assert (risk >= chance24 - 1e-7).all()


@needs_r
def test_r_looks_at_nothing_filed_on_or_after_the_day(tmp_path):
    """A second deal's later months were filed on the day of the refit. R has to fit as if they did not exist."""
    x, periods, off, paid = made_up(8000)
    both = F.join([as_loans(x, periods, off, paid)] * 2)
    both.deal[8000:] = 1
    seen = np.minimum(periods, 4)
    early = as_loans(x, seen, off & (periods <= 4), paid & (periods <= 4))
    cut = F.join([as_loans(x, periods, off, paid), early])
    cut.deal[8000:] = 1
    sold, day = [dt.date(2017, 1, 5), dt.date(2018, 6, 1)], np.datetime64("2020-01-01")
    first = (np.array(["2019-12-20"], "datetime64[D]"), np.array([24]))
    runs = {"all": (both, (np.array(["2019-11-15", day], "datetime64[D]"), np.array([12, 24]))), "cut": (cut, (np.array(["2019-11-15"], "datetime64[D]"), np.array([12])))}
    got = {}
    for name, (loans, second) in runs.items():
        folder = tmp_path / name
        folder.mkdir()
        C.hand_over_sample(folder, NAMES, loans, sold, [first, second])
        pd.DataFrame(columns=["deal", "day", "age", "loans"]).to_csv(folder / "tests.csv", index=False)
        run_r("scorecard.R", folder, DAY)
        got[name] = pd.read_csv(folder / f"effects_{DAY}.csv")
    assert got["all"].equals(got["cut"]) and got["all"].loan_periods.sum() == len(NAMES) * (periods.sum() + seen.sum())


# ------------------------------------------------------------------------------ setting the two side by side
def test_endings_are_compared_by_what_happened_and_when():
    """A loan taken out in the deal's last month is open to the end in both, whatever each side calls it."""
    r = {"ending": np.array([1, 2, 0, 3, 2, 1]), "month": np.array([3, 4, 6, 2, 1, 5]), "event": np.array([1, 2, 0, 0, 2, 1]), "age": np.array([4, 5, 7, 2, 2, 6])}
    p = pd.DataFrame({"ending": [1, 2, 3, 3, 2, 2], "end_month": [3, 4, 6, 2, 1, 5], "last_month": [3, 4, 6, 2, 0, 5], "opening_balance": [1000, 1000, 1000, 1000, 0, 1000], "score": [600, None, 700, 100, 640, 640]})
    t = C.side_by_side(r, p, months=6, first_months=2)
    assert len(t) == 5 and t.apart.tolist() == [False, False, False, False, True]              # the loan with no balance at the cutoff is not in it
    assert t.band.tolist() == [groups.score_band(np.array([x]))[0] for x in (600, 0, 700, 100, 640)]


def test_curves_are_shown_only_while_30_loans_are_left():
    rng = np.random.default_rng(3)
    loans = pd.DataFrame({"event": rng.integers(0, 3, 400), "age": rng.integers(0, 12, 400), "band": np.where(np.arange(400) < 100, 3, -1)})
    told = pd.concat([C.outcomes(g.event.to_numpy(), g.age.to_numpy()).assign(group=n) for n, g in (("all", loans), ("580 to 619", loans[loans.band == 3]), ("no score", loans[loans.band == -1]))])
    told.loc[(told.group == "all") & (told.age == 2), "paid_off"] += 0.001
    t = C.curves_beside(told, loans)
    assert set(t.group) == {"all", "580 to 619", "no score"} and t.gap.max() == pytest.approx(0.001)
    small = t[t.at_risk < config.MIN_GROUP]
    assert len(small) and small[["r_charged_off", "python_charged_off", "r_paid_off", "python_paid_off", "at_risk"]].isna().all().all() or small.empty
    assert (t.at_risk.dropna() >= config.MIN_GROUP).all() and t.at_risk.isna().any()


def test_a_weight_with_fewer_than_30_loans_behind_it_is_not_shown():
    r = pd.DataFrame({"input": ["rate", "rate", "rate"], "bin": [0, 1, 2], "loans": [500, 29, 0], "loan_periods": [900, 60, 0], "off": [0.1, 0.2, 0.0], "paid": [0.0, 0.1, 0.0]})
    python = pd.DataFrame({"input": ["rate", "rate", "rate"], "bin": [0, 1, 2], "effect_off": [0.1, 0.25, 0.0], "effect_paid": [0.0, 0.1, 0.0]})
    t = C.weights_beside(r, python)
    assert t.bin.tolist() == [0, 1] and t.loans.tolist()[0] == 500 and np.isnan(t.loans[1]) and np.isnan(t.r_off[1]) and t.gap_off.tolist() == pytest.approx([0, -0.05])


def test_the_registered_numbers_follow_from_the_stored_tables(tmp_path):
    """What is on the site and in the validation report comes from validation/results, which anyone can open."""
    res = Results(tmp_path / "r.json")
    C.register(res)
    stored = {k: v for k, v in Results.load().entries.items() if k.startswith("validation.")}
    assert stored and {k: v["text"] for k, v in res.entries.items()} == {k: v["text"] for k, v in stored.items()}


@pytest.mark.parametrize("name", ["endings", "curves", "weights", "scores"])
def test_nothing_stored_is_about_fewer_than_30_loans(name):
    t = pd.read_csv(C.KEPT / f"{name}.csv")
    for c in ("loans", "at_risk", "charged_off", "loan_periods"):
        if c in t:
            assert (t[c].dropna() >= config.MIN_GROUP).all(), c
    assert "loan" not in t


@pytest.mark.parametrize("gap, words", [(0, "0"), (0.0000136, "0.00001"), (0.00161, "0.002"), (5.8e-14, "under 0.000001"), (2.4e-7, "under 0.000001")])
def test_a_gap_is_shown_to_its_first_digit_and_never_smaller_than_a_millionth(gap, words):
    assert C.tiny(gap) == words
