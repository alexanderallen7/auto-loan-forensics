"""Train on the past, test on the future: every model refit twice a year and scored on the deals sold in
the six months after (docs/plan.md, section 8)."""
from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from . import frame as F, hazard, score
from .boosted import Boosted, choose
from .frame import AT, FEATURES
from .scorecard import FULL, Scorecard

OUT = config.LAKE / "models"
LONG, SHORT = 24, 12                              # three-month periods: six years for the pool's losses, three for each loan
POOL_LOANS = 20_000                               # loans per deal behind the six-year curve of the pool's losses
CHECKED_LOANS = 2_000                             # training loans per deal the models are scored on after learning from them
ALL_INPUTS = [f for f in FEATURES]
PICKED = (dt.date(2019, 7, 1), dt.date(2020, 1, 1))      # boosting settings: fit on what was public on the first day, scored on what came out by the second
MODELS = {"score": "Credit score alone", "rate": "The lender's rate alone", "scorecard": "Scorecard", "boosted": "Gradient boosting",
          "scorecard_no_rate": "Scorecard without the rate", "boosted_no_rate": "Gradient boosting without the rate"}


def refits(last: dt.date | None = None) -> list[dt.date]:
    first, end = dt.date.fromisoformat(config.FIRST_REFIT), last or dt.date.fromisoformat(config.LAST_REFIT)
    days = [dt.date(y, m, 1) for y in range(first.year, end.year + 1) for m in (1, 7)]
    return [d for d in days if first <= d <= end]


def half_year_after(day: dt.date) -> dt.date:
    return dt.date(day.year, 7, 1) if day.month == 1 else dt.date(day.year + 1, 1, 1)


@dataclass
class Pool:
    """The deals and the training sample drawn from them."""
    deals: pd.DataFrame
    public: list[tuple[np.ndarray, np.ndarray]]    # per deal: filing days and the age each brought it to
    loans: F.Loans
    written: tuple[np.ndarray, np.ndarray, np.ndarray]      # charge-offs of those loans, and the ones taken back: row, age, dollars

    def known(self, day: dt.date) -> np.ndarray:
        return np.array([F.age_known(filed, ages, day) if sold < day else 0 for (filed, ages), sold in zip(self.public, self.deals.sold)])


def prepare(deals: pd.DataFrame, sample: int = config.LOANS_PER_DEAL) -> Pool:
    deals = deals.sort_values(["sold", "deal"]).reset_index(drop=True)
    parts = [F.load(r.deal, i, r.first_months, r.cutoff, sample) for i, r in enumerate(deals.itertuples())]
    written, before = [], 0
    for r, part in zip(deals.itertuples(), parts):
        row, age, dollars = F.written_off(r.deal, part.loan, r.first_months)
        written.append((row + before, age, dollars))
        before += len(part)
    return Pool(deals, [F.ages_public(r.deal, r.first_months) for r in deals.itertuples()], F.join(parts), tuple(np.concatenate(x) for x in zip(*written)))


def history(pool: Pool, day: dt.date) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Periods watched, charge-offs and payoffs of the training sample, as known on a day."""
    return hazard.exposure(pool.loans.event, pool.loans.age, pool.known(day)[pool.loans.deal])


def newest_file(pool: Pool, periods: np.ndarray, day: dt.date) -> np.datetime64:
    """The day the newest loan file behind these periods was filed. A refit may only read files from before its own day."""
    reached = np.zeros(len(pool.deals), int)
    np.maximum.at(reached, pool.loans.deal, periods.astype(int) * config.PERIOD_MONTHS)
    newest = max(filed[np.searchsorted(ages, age)] for (filed, ages), age in zip(pool.public, reached) if age)
    if newest >= np.datetime64(day):
        raise ValueError(f"the refit of {day} would learn from a file of {newest}")
    return newest


def settings(pool: Pool, threads: int = 0) -> dict:
    """The gradient boosting settings, chosen once on results public in 2019 (section 8)."""
    first, second = PICKED
    before, after = history(pool, first), history(pool, second)
    newest_file(pool, before[0], first), newest_file(pool, after[0], min(second, refits()[0]))
    best, trees, tried = choose(pool.loans.x, before, after[0], after[1], ALL_INPUTS, threads)
    return {"settings": best, "trees": trees, "tried": tried}


def balance_factor(pool: Pool, periods: np.ndarray, off: np.ndarray, day: dt.date) -> dict[int, float]:
    """What was written off by a day over the scheduled balance, for each lender with enough charge-offs, and overall."""
    at = np.flatnonzero(off)
    some = pool.loans.take(at)
    planned = hazard.scheduled(some.owed, some.x[:, AT["rate"]], some.x[:, AT["months_left"]], int(periods.max()))
    planned = planned[np.arange(len(at)), periods[at] - 1]
    lender = some.x[:, AT["lender"]].astype(int)
    row, age, dollars = pool.written
    filed = off[row] & (age <= pool.known(day)[pool.loans.deal[row]])          # a car sold or a loan taken back later is not known yet
    top = np.bincount(pool.loans.x[row[filed], AT["lender"]].astype(int), dollars[filed], len(F.LENDERS))
    bottom = np.bincount(lender, planned, len(F.LENDERS))
    count = np.bincount(lender, minlength=len(F.LENDERS))
    overall = float(top.sum() / bottom.sum())
    return {-1: overall, **{i: float(top[i] / bottom[i]) for i in range(len(F.LENDERS)) if count[i] >= 500 and bottom[i] > 0}}


def fit_all(pool: Pool, day: dt.date, chosen: dict, threads: int = 0) -> tuple[dict, dict]:
    periods, off, paid = history(pool, day)
    newest, use = newest_file(pool, periods, day), periods > 0
    x, p, c, d = pool.loans.x[use], periods[use], off[use], paid[use]
    less = [n for n in FULL if n != "rate"]
    boosted = lambda names: Boosted(names, chosen["settings"], chosen["trees"], threads).fit(x, p, c, d)
    models = {"score": Scorecard(["score"]).fit(x, p, c, d), "rate": Scorecard(["rate"]).fit(x, p, c, d),
              "scorecard": Scorecard(FULL).fit(x, p, c, d), "scorecard_no_rate": Scorecard(less).fit(x, p, c, d),
              "boosted": boosted(ALL_INPUTS), "boosted_no_rate": boosted([n for n in ALL_INPUTS if n != "rate"])}
    facts = {"day": day, "loans": int(use.sum()), "deals": int(len(np.unique(pool.loans.deal[use]))), "loan_periods": int(p.sum()), "charge_offs": int(c.sum()),
             "payoffs": int(d.sum()), "periods": int(p.max()), "last_filing": newest,
             "balance_factor": balance_factor(pool, periods, off, day)}
    return models, facts


def learned(models: dict, pool: Pool, day: dt.date) -> dict:
    """How well each model ranks loans it has just learned from, inside every deal with 24 months out by the day. Set beside the
    test scores, it shows how much a model holds on to that is true only of the loans it saw."""
    horizon, start = min(config.HORIZONS), np.searchsorted(pool.loans.deal, np.arange(len(pool.deals) + 1))
    rng, total, got = np.random.default_rng(config.SEED + 23), 0, {m: [] for m in models}
    old = np.flatnonzero(pool.known(day) >= horizon)
    for d in old:
        lo, hi = start[d], start[d + 1]
        some = pool.loans.take(lo + np.sort(rng.choice(hi - lo, min(CHECKED_LOANS, hi - lo), replace=False)))
        bad, known = F.label(some.event, some.age, horizon)
        some, bad = some.take(known), bad[known]
        total += len(some)
        if min(bad.sum(), (~bad).sum()) < score.MIN_EVENTS:
            continue
        for name, m in models.items():
            off, paid = m.chances(some.x, horizon // config.PERIOD_MONTHS)
            got[name].append(score.auc(bad, hazard.follow(off, paid, np.ones_like(off))[0][:, -1]))
    return {"deals": len(old), "loans": total, "auc": {m: float(np.mean(v)) if v else None for m, v in got.items()}}


def test_deal(models: dict, deal, seen: np.ndarray | None, factor: dict[int, float]) -> tuple[list[dict], list[dict], pa.Table]:
    """Score every model on one deal the models have never seen: on all its loans, and on the ones whose rate the lender didn't
    subsidize to sell a car."""
    loans = F.load(deal.deal, 0, deal.first_months, deal.cutoff)
    fresh = np.ones(len(loans), bool) if seen is None else ~np.isin(loans.loan, seen)
    rng = np.random.default_rng(config.SEED)
    drawn = np.sort(rng.choice(len(loans), min(POOL_LOANS, len(loans)), replace=False))
    planned = hazard.scheduled(loans.owed, loans.x[:, AT["rate"]], loans.x[:, AT["months_left"]], LONG)
    lender, plain = int(loans.x[0, AT["lender"]]), loans.x[:, AT["subsidized"]] == 0
    scores, curves, risk = [], [], {}
    for name, m in models.items():
        off, paid = m.chances(loans.x, SHORT)
        by_end, _ = hazard.follow(off, paid, planned[:, :SHORT])
        for horizon in config.HORIZONS:
            if deal.age < horizon:
                continue
            bad, known = F.label(loans.event, loans.age, horizon)
            for part, some in (("all", fresh), ("unsubsidized", fresh & plain)):
                use = some & known                                              # a loan bought back before then has no answer
                scores.append({"deal": deal.deal, "model": name, "horizon": horizon, "part": part, "left_out": int((some & ~known).sum()), **score.measure(bad[use], by_end[use, horizon // config.PERIOD_MONTHS - 1])})
        if name in ("boosted", "scorecard", "boosted_no_rate"):
            risk[name] = by_end[:, -1]
        if name in ("boosted", "scorecard"):                                    # the whole pool, for six years
            off, paid = m.chances(loans.x[drawn], LONG)
            _, lost = hazard.follow(off, paid, planned[drawn])
            curve = np.cumsum(lost.sum(0)) / loans.owed[drawn].sum() * factor.get(lender, factor[-1])
            curves.append({"deal": deal.deal, "model": name, "gross": curve.astype(float).tolist()})
    kept = pa.table({"loan": loans.loan, "fresh": fresh, **{f"risk_{k}": v for k, v in risk.items()}})
    return scores, curves, kept


def repeated(deals: pd.DataFrame) -> dict[str, np.ndarray]:
    """For each deal, the loans that were in a deal sold earlier."""
    parts = [F.load(r.deal, i, r.first_months, r.cutoff) for i, r in enumerate(deals.itertuples())]
    out = {}
    order = np.concatenate([p.deal for p in parts])
    flag = F.seen_before(np.concatenate([p.id for p in parts]), order)
    at = 0
    for r, p in zip(deals.itertuples(), parts):
        mine = flag[at:at + len(p)]
        out[r.deal], at = p.loan[mine], at + len(p)
    return out


def tested(deals: pd.DataFrame, day: dt.date) -> pd.Series:
    """Which deals a refit is tested on: sold in the half-year after it, with their loan file out by the sale and 24 months behind them."""
    return (deals.sold >= day) & (deals.sold < half_year_after(day)) & deals.public_at_sale & (deals.age >= min(config.HORIZONS))


def run(deals: pd.DataFrame, say=print, threads: int = 0, days: list[dt.date] | None = None, sample: int = config.LOANS_PER_DEAL) -> None:
    """Fit and score at every date. Each date's results are stored, and a date already done is skipped."""
    OUT.mkdir(parents=True, exist_ok=True)
    deals = deals[deals.reconciles].sort_values(["sold", "deal"]).reset_index(drop=True)
    pool = prepare(deals, sample)
    say(f"models: {len(pool.loans):,} loans drawn from {len(deals)} deals")
    path = OUT / "settings.json"
    if path.exists():
        chosen = json.loads(path.read_text())
    else:
        chosen = settings(pool, threads)
        path.write_text(json.dumps(chosen, indent=1), encoding="utf-8")
        say(f"models: settings chosen on 2019 results: {chosen['settings']}, {chosen['trees']} trees")
    twice = {}
    for lender_family in family(deals):
        twice |= repeated(deals[deals.lender.isin(lender_family)])
    for day in days or refits():
        done = OUT / f"scores_{day}.parquet"
        tests = deals[tested(deals, day)]
        if done.exists() or tests.empty:
            continue
        began = time.time()
        models, facts = fit_all(pool, day, chosen, threads)                                    # stops if it would read a file from the day itself or later
        facts["learned"] = learned(models, pool, day)
        fitted = time.time() - began
        scores, curves = [], []
        (OUT / "risk").mkdir(exist_ok=True)
        for deal in tests.itertuples():
            s, c, kept = test_deal(models, deal, twice.get(deal.deal), facts["balance_factor"])
            scores += s
            curves += c
            pq.write_table(kept, OUT / "risk" / f"{deal.deal}.parquet", compression="zstd")
        keep_models(models, facts, day)
        pq.write_table(pa.Table.from_pylist(curves), OUT / f"curves_{day}.parquet")
        for r in scores:
            for k in ("hist_bad", "hist_good", "hist_sum"):
                r[k] = r[k].tolist()
        pq.write_table(pa.Table.from_pylist(scores), done.with_suffix(".part"), compression="zstd")
        done.with_suffix(".part").replace(done)
        say(f"models: {day}: fit on {facts['deals']} deals, {facts['charge_offs']:,} charge-offs in {fitted:.0f}s, scored {len(tests)} deals in {time.time() - began - fitted:.0f}s")


FAMILIES = (("santander-drive", "drive"), ("americredit", "gm-financial"), ("carmax", "carmax-select"), ("exeter", "exeter-select"), ("world-omni", "world-omni-select"),
            ("bridgecrest", "carvana"), ("volkswagen", "porsche"))


def family(deals: pd.DataFrame) -> list[tuple[str, ...]]:
    """Lenders under one roof, where the same loan could turn up in two deals."""
    grouped = [f for f in FAMILIES if any(x in set(deals.lender) for x in f)]
    known = {x for f in FAMILIES for x in f}
    return grouped + [(x,) for x in sorted(set(deals.lender) - known)]


def keep_models(models: dict, facts: dict, day: dt.date) -> None:
    """The scorecard's points and the boosted model's gains, for the methods page and the validation report."""
    card = models["scorecard"]
    rows = []
    for j, name in enumerate(card.names):
        for k in range(card.sizes[j]):
            rows.append({"input": name, "bin": k, "effect_off": float(card.off[1][card.level[j, k]]), "effect_paid": float(card.paid[1][card.plain[j, k]]), "exposure": float(card.seen[j][k])})
    gains = {n: float(g) for n, g in zip(models["boosted"].off.feature_name(), models["boosted"].off.feature_importance("gain"))}
    out = {**{k: v for k, v in facts.items() if k not in ("day", "last_filing", "balance_factor")}, "day": str(day), "last_filing": str(facts["last_filing"]),
           "balance_factor": {F.LENDERS[k] if k >= 0 else "all": v for k, v in facts["balance_factor"].items()}, "scorecard": rows, "periods_off": [float(a) for a in card.off[0]],
           "states": None if card.state_group is None else {s: int(g) for s, g in zip(F.STATES, card.state_group)}, "gain": gains}
    (OUT / f"model_{day}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    models["boosted"].off.save_model(str(OUT / f"boosted_off_{day}.txt"))
    models["boosted"].paid.save_model(str(OUT / f"boosted_paid_{day}.txt"))
