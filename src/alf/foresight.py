"""Question 3: did the lender see it coming? (docs/plan.md, section 9)

Four forecasts of each deal's cumulative net loss, as a share of the pool at cutoff, all as of the day the
deal was sold: (a) the lender's published number, (b) that number corrected for the lender's own record,
(c) the average of the lender's recent deals, and (d) the loan model. A result counts as public on the day
the report that shows it was filed.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, pricing
from .ingest import deal_months as D
from .ingest import forecasts as F
from .results import Results, fmt_int, fmt_num, fmt_pct, fmt_points, fmt_signed, slug

LONGEST = 96                                      # months a curve is carried for
FROM_CLOSING = ("carmax", "carmax-select")        # their yearly timing starts at the closing date
NAMES = {"a": "The lender's published number", "b": "That number, corrected", "c": "The lender's recent deals", "d": "The loan model"}
TARGETS = ("24", "36", "end")
SETTLED = 12                                      # months of reports before a deal's losses say much against a published number


@dataclass
class Deal:
    """What one deal's reports and prospectus say."""
    deal: str
    lender: str
    group: str | None
    sold: dt.date
    cutoff: dt.date
    size: float
    ended: bool
    age: np.ndarray                                # deal age at the end of each reported month
    net: np.ndarray                                # cumulative net loss, share of the pool
    gross: np.ndarray                              # cumulative charge-offs, share of the pool. nan where not reported
    back: np.ndarray                               # cumulative recoveries
    filed: np.ndarray                              # the day each of those became public
    curve: np.ndarray | None                       # published cumulative net loss by age, 0 to LONGEST
    info: dict = field(default_factory=dict)

    @property
    def last(self) -> int:
        return int(self.age[-1])

    def at(self, age: float, day: dt.date | None = None) -> float | None:
        """The loss at an age, if it had been reported by a day. A deal that ended stays at its last figure."""
        public = self.age if day is None else self.age[self.filed <= np.datetime64(day)]
        if not len(public) or public[-1] < age and not (self.ended and len(public) == len(self.age)):
            return None
        i = int(np.searchsorted(self.age, min(age, public[-1])))
        return float(self.net[i]) if self.age[i] - min(age, public[-1]) <= 1 else None

    def seen(self, day: dt.date) -> int:
        """The age of the last report public on a day."""
        public = self.age[self.filed <= np.datetime64(day)]
        return int(public[-1]) if len(public) else 0


def published_curve(row: dict, cutoff: dt.date, sold: dt.date) -> np.ndarray | None:
    """The published assumption at each age from 0 to LONGEST months after the cutoff."""
    if not row.get("published") or not row.get("curve"):
        return None
    months = np.r_[0.0, np.asarray(row["curve"], float)]
    ages = np.arange(LONGEST + 1, dtype=float)
    if row["lender"] in FROM_CLOSING:
        ages = np.maximum(ages - max(0.0, (sold - cutoff).days / 30.4375), 0)
    return np.interp(ages, np.arange(len(months)), months)


def load(deals: pd.DataFrame) -> dict[str, Deal]:
    told = {r["deal"]: r for r in pq.read_table(F.OUT).to_pylist()}
    out = {}
    for r in deals.itertuples():
        t = pq.read_table(D.DEAL_MONTHS / f"{r.deal}.parquet").to_pandas().sort_values("period")
        t = t[t.cum_net_loss.notna()]
        if t.empty:
            continue
        running = lambda c: np.where(t[c].isna().cumsum() > 0, np.nan, t[c].fillna(0).cumsum()) / r.pool
        out[r.deal] = Deal(r.deal, r.lender, r.credit_group, r.sold, r.cutoff, r.pool, bool(r.ended), (t.period - r.first_period + r.first_months).to_numpy(int),
                           t.cum_net_loss.to_numpy(float) / r.pool, running("charged_off"), running("recovered"),
                           np.maximum.accumulate(t.filed.to_numpy().astype("datetime64[D]")), published_curve(told.get(r.deal, {}), r.cutoff, r.sold))
    return out


def earlier(book: dict[str, Deal], lender: str, day: dt.date) -> list[Deal]:
    """The lender's deals sold before a day, newest first."""
    return sorted((d for d in book.values() if d.lender == lender and d.sold < day), key=lambda d: (d.sold, d.deal), reverse=True)


def average_timing(book: dict[str, Deal], group: str | None, day: dt.date) -> np.ndarray | None:
    """How losses build up, as a share of the total, on average over the curves published by a day for deals
    in the same credit group."""
    shapes = [d.curve / d.curve[-1] for d in book.values() if d.curve is not None and d.curve[-1] > 0 and d.group == group and d.sold <= day]
    return np.mean(shapes, axis=0) if shapes else None


def correction(book: dict[str, Deal], deal: Deal) -> tuple[float, list[str]]:
    """Actual over published losses on the lender's last four deals with a year of results public at the sale."""
    top = bottom = 0.0
    used = []
    for d in earlier(book, deal.lender, deal.sold):
        age = d.seen(deal.sold)
        if d.curve is None or age < config.MIN_RATIO_MONTHS or len(used) == config.RECENT_DEALS:
            continue
        top, bottom = top + d.at(age, deal.sold), bottom + float(np.interp(age, np.arange(LONGEST + 1), d.curve))
        used.append(d.deal)
    return (top / bottom if used and bottom > 0 else 1.0), used


def record(book: dict[str, Deal], deal: Deal, age: int, timing: np.ndarray | None) -> tuple[float | None, list[str]]:
    """The lender's average actual loss at this age, over its last four deals to reach it by the sale."""
    before = earlier(book, deal.lender, deal.sold)
    there = [(d, v) for d in before if (v := d.at(age, deal.sold)) is not None][:config.RECENT_DEALS]
    if len(there) >= 2:
        return float(np.mean([v for _, v in there])), [d.deal for d, _ in there]
    young = [(d, d.seen(deal.sold)) for d in before if d.seen(deal.sold) >= config.MIN_RATIO_MONTHS][:config.RECENT_DEALS]
    if not young or timing is None:
        return None, []
    at = lambda x: float(np.interp(x, np.arange(LONGEST + 1), timing))
    carried = [d.at(a, deal.sold) * (at(age) / at(a) if a < age and at(a) > 0 else 1.0) for d, a in young]
    return float(np.mean(carried)), [d.deal for d, _ in young]


def recovery_rate(book: dict[str, Deal], deal: Deal, day: dt.date) -> float:
    """Recoveries over charge-offs in reports filed before a day: the lender's last four deals with a year of
    them, or else every such deal in the same credit group, or else every deal."""
    newest = lambda d: int((d.filed < np.datetime64(day)).sum()) - 1
    a_year = lambda d: (i := newest(d)) >= 0 and d.age[i] >= config.MIN_RATIO_MONTHS

    def ratio(some: list[Deal]) -> float | None:
        top = bottom = 0.0
        for d in filter(a_year, some):
            i = newest(d)
            if np.isfinite(d.gross[i]) and np.isfinite(d.back[i]):
                top, bottom = top + d.back[i], bottom + d.gross[i]
        return top / bottom if bottom > 0 else None
    own = [d for d in earlier(book, deal.lender, day) if a_year(d)][:config.RECENT_DEALS]
    for some in (own, [d for d in book.values() if d.group == deal.group and d.sold < day], [d for d in book.values() if d.sold < day]):
        if (r := ratio(some)) is not None:
            return float(np.clip(r, 0, 0.95))
    return 0.0


def model_curves(book: dict[str, Deal], model: str = "boosted") -> dict[str, np.ndarray]:
    """The model's cumulative net loss by age for each test deal."""
    from .risk import study                       # here, so that the site and the weekly job load no model packages
    out = {}
    for path in sorted(study.OUT.glob("curves_*.parquet")):
        day = dt.date.fromisoformat(path.stem.split("_")[-1])
        for r in pq.read_table(path).to_pylist():
            if r["model"] == model and r["deal"] in book:
                gross = np.r_[0.0, r["gross"]]
                got = np.interp(np.arange(LONGEST + 1), np.arange(len(gross)) * config.PERIOD_MONTHS, gross)
                out[r["deal"]] = got * (1 - recovery_rate(book, book[r["deal"]], day))
    return out


def curves(book: dict[str, Deal], deal: Deal, model: np.ndarray | None) -> dict[str, np.ndarray | None]:
    """All four forecasts of a deal at every age from 0 to LONGEST. (c) is worked out at every age."""
    a = deal.curve
    timing = a / a[-1] if a is not None and a[-1] > 0 else average_timing(book, deal.group, deal.sold)
    ratio, _ = correction(book, deal)
    c = [record(book, deal, k, timing)[0] for k in range(1, LONGEST + 1)]
    return {"a": a, "b": None if a is None else a * ratio, "c": None if any(v is None for v in c) else np.r_[0.0, c], "d": model}


def table(book: dict[str, Deal], deals: pd.DataFrame, model: str = "boosted") -> pd.DataFrame:
    """One row per deal and target with the actual loss and the four forecasts. `scored` marks the deals in the
    main comparison, where all four exist."""
    fitted = model_curves(book, model)
    rows = []
    for r in deals[deals.reconciles & (deals.sold >= dt.date.fromisoformat(config.FIRST_REFIT))].itertuples():
        if r.deal not in book:
            continue
        d = book[r.deal]
        got = curves(book, d, fitted.get(r.deal))
        for target in TARGETS:
            age = d.last if target == "end" else int(target)
            if target == "end" and not d.ended or age > d.last:
                continue
            row = {"deal": r.deal, "lender": r.lender, "lender_name": r.lender_name, "group": r.credit_group, "sold": r.sold, "year": r.sale_year, "quarter": r.sale_quarter,
                   "target": target, "age": age, "actual": d.at(age), **{k: None if v is None else float(v[age]) for k, v in got.items()}}
            row["scored"] = all(row[k] is not None for k in "abcd") and row["actual"] is not None
            row["no_number"] = row["a"] is None and row["c"] is not None and row["d"] is not None and row["actual"] is not None
            rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------- comparing them
def two_way(lender: np.ndarray, quarter: np.ndarray, draws: int, seed: int) -> np.ndarray:
    """Lenders are redrawn and quarters are redrawn. A deal's weight is the product of the two draws."""
    rng = np.random.default_rng(seed)
    _, i = np.unique(lender, return_inverse=True)
    _, j = np.unique(quarter, return_inverse=True)
    pick = lambda n: rng.multinomial(n, np.full(n, 1 / n), draws)
    return (pick(i.max() + 1)[:, i] * pick(j.max() + 1)[:, j]).astype(float)


def cells(lender: np.ndarray, quarter: np.ndarray, draws: int, seed: int) -> np.ndarray:
    """The check: each lender's deals in a quarter are redrawn as one block."""
    _, k = np.unique([f"{a}|{b}" for a, b in zip(lender, quarter)], return_inverse=True)
    n = k.max() + 1
    return np.random.default_rng(seed).multinomial(n, np.full(n, 1 / n), draws)[:, k].astype(float)


def _mean(w: np.ndarray, x: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return w @ x / w.sum(1)


def compare(res: Results, rows: pd.DataFrame, key: str, which: str = "abcd", draws: int = config.FORECAST_DRAWS) -> dict:
    """Average misses in points of the pool, and the model against each of the others."""
    add = lambda k, v, t, note="": res.add(f"{key}.{k}", v, t, "foresight.compare", note)
    actual = rows.actual.to_numpy(float)
    miss = {k: rows[k].to_numpy(float) - actual for k in which}
    lender, quarter = rows.lender.to_numpy(str), rows.quarter.to_numpy(str)
    ways = {"two_way": two_way(lender, quarter, draws, config.SEED + 31), "cells": cells(lender, quarter, draws, config.SEED + 32)}
    out = {"deals": len(rows), "lenders": int(rows.lender.nunique()), "actual": float(actual.mean()), "forecasts": {}, "gaps": {}}
    add("deals", len(rows), fmt_int(len(rows)), "deals scored"), add("lenders", out["lenders"], fmt_int(out["lenders"]), "lenders among them")
    add("actual", out["actual"], fmt_pct(out["actual"], 2), "average actual net loss, share of the pool")
    for k in which:
        low, high = pricing.interval(_mean(ways["two_way"], np.abs(miss[k])))
        f = {"error": float(np.abs(miss[k]).mean()), "error_low": float(low), "error_high": float(high), "bias": float(miss[k].mean()), "median": float(np.median(np.abs(miss[k])))}
        out["forecasts"][k] = f
        add(f"{k}.error", f["error"], fmt_points(f["error"], 2), f"{NAMES[k]}: average miss, points of the pool")
        add(f"{k}.error_low", f["error_low"], fmt_points(f["error_low"], 2), "lower end of the 95% interval"), add(f"{k}.error_high", f["error_high"], fmt_points(f["error_high"], 2), "upper end")
        add(f"{k}.bias", f["bias"], fmt_points(f["bias"], 2), "average forecast less actual"), add(f"{k}.median", f["median"], fmt_points(f["median"], 2), "middle miss")
    for other in which.replace("d", ""):
        gap = np.abs(miss["d"]) - np.abs(miss[other])
        g = {"gap": float(gap.mean())}
        for name, w in ways.items():
            low, high = pricing.interval(_mean(w, gap))
            g |= {f"{name}_low": float(low), f"{name}_high": float(high)}
        g["model_better"] = g["two_way_high"] < 0
        g["model_worse"] = g["two_way_low"] > 0
        out["gaps"][other] = g
        for part in ("gap", "two_way_low", "two_way_high", "cells_low", "cells_high"):
            add(f"d_less_{other}.{part}", g[part], fmt_signed(g[part]), f"the model's average miss less that of ({other})")
    return out


def every_deal(res: Results, rows: pd.DataFrame, target: str, draws: int = config.FORECAST_DRAWS) -> dict:
    """The model against the lender's recent deals wherever both forecasts exist. Lenders that publish no number are only
    in this one, so it also names the lender the model missed by most."""
    some = rows[(rows.target == target) & rows.c.notna() & rows.d.notna() & rows.actual.notna()].astype({"c": float, "d": float, "actual": float})
    key = f"foresight.everyone.{target}"
    out = compare(res, some, key, "cd", draws)
    miss = pd.DataFrame({"lender": some.lender_name, "c": some.c - some.actual, "d": some.d - some.actual})
    out["lenders_misses"] = {name: {"deals": len(m), **{f"{k}_error": float(m[k].abs().mean()) for k in "cd"}, **{f"{k}_bias": float(m[k].mean()) for k in "cd"}, "above": int((m.d < 0).sum())} for name, m in miss.groupby("lender")}
    out["worst"] = worst = max(out["lenders_misses"], key=lambda name: out["lenders_misses"][name]["d_error"])
    got, add = out["lenders_misses"][worst], lambda k, v, t, note: res.add(f"{key}.worst.{k}", v, t, "foresight.every_deal", note)
    add("name", worst, worst, "the lender the model missed by most"), add("deals", got["deals"], fmt_int(got["deals"]), "its deals in this comparison"), add("above", got["above"], fmt_int(got["above"]), "how many of them lost more than the model expected")
    for k in "cd":
        add(f"{k}.error", got[f"{k}_error"], fmt_points(got[f"{k}_error"], 2), f"{NAMES[k]}: average miss there"), add(f"{k}.bias", got[f"{k}_bias"], fmt_points(got[f"{k}_bias"], 2), "average forecast less actual")
    return out


def run(res: Results, deals: pd.DataFrame, draws: int = config.FORECAST_DRAWS) -> tuple[dict, pd.DataFrame, dict[str, Deal]]:
    res.drop_prefix("foresight.")
    book = load(deals[deals.reconciles])
    rows = table(book, deals)
    out: dict = {"targets": {}, "no_number": {}, "everyone": {}, "scorecard": {}}
    beats = []
    card = table(book, deals, "scorecard").set_index(["deal", "target"])
    for target in TARGETS:
        some = rows[(rows.target == target) & rows.scored]
        if len(some) >= 5:
            got = compare(res, some, f"foresight.{target}", draws=draws)
            by_year = []
            for year, part in some.groupby("year"):
                line = {"year": int(year), "deals": len(part), "actual": float(part.actual.mean())}
                for k in "abcd":
                    line[k], line[f"{k}_bias"] = float((part[k] - part.actual).abs().mean()), float((part[k] - part.actual).mean())
                    res.add(f"foresight.{target}.year.{year}.{k}.error", line[k], fmt_points(line[k], 2), "foresight.run", f"{NAMES[k]}: average miss on deals sold in {year}")
                    res.add(f"foresight.{target}.year.{year}.{k}.bias", line[f"{k}_bias"], fmt_points(line[f"{k}_bias"], 2), "foresight.run", "average forecast less actual")
                res.add(f"foresight.{target}.year.{year}.deals", len(part), fmt_int(len(part)), "foresight.run", "deals scored")
                by_year.append(line)
            got["by_year"] = by_year
            out["targets"][target] = got
            if target != "end":
                beats.append(got["gaps"]["b"]["model_better"] and got["gaps"]["c"]["model_better"])
            other = card.loc[[(d, target) for d in some.deal]]
            error = float((other.d - other.actual).abs().mean())
            out["scorecard"][target] = error
            res.add(f"foresight.{target}.scorecard.error", error, fmt_points(error, 2), "foresight.run", "average miss with the scorecard in place of gradient boosting")
        none = rows[(rows.target == target) & rows.no_number]
        if len(none) >= 5:
            out["no_number"][target] = compare(res, none, f"foresight.no_number.{target}", "cd", draws)
        out["everyone"][target] = every_deal(res, rows, target, draws)
    out["model_adds"] = len(beats) == 2 and all(beats)
    res.add("foresight.model_adds", out["model_adds"], "yes" if out["model_adds"] else "no", "foresight.run",
            "the rule fixed in advance: a lower average miss than (b) and (c), with both intervals clear of zero, at both month 24 and month 36")
    out["against_published"], out["now"] = against_published(res, book, deals), at_the_latest_report(res, book)
    out["updates"] = updates(res, book, rows)
    return out, rows, book


def against_published(res: Results, book: dict[str, Deal], deals: pd.DataFrame) -> dict:
    """Actual losses over the published assumption at the same age, for every deal with a number."""
    names = deals.set_index("deal").lender_name
    bought = (deals.bought_after_loss / deals["pool"]).set_axis(deals.deal)
    out = {}
    for target in TARGETS:
        ratio, who = [], []
        for d in book.values():
            age = d.last if target == "end" else int(target)
            if d.curve is None or age > d.last or target == "end" and not d.ended or d.curve[min(age, LONGEST)] <= 0:
                continue
            ratio.append(d.at(age) / d.curve[min(age, LONGEST)])
            who.append(d)
        if len(ratio) < 5:
            continue
        ratio = np.array(ratio)
        got = {"deals": len(ratio), "median": float(np.median(ratio)), "low": float(np.quantile(ratio, 0.1)), "high": float(np.quantile(ratio, 0.9)), "above": int((ratio > 1).sum()),
               "lenders": {}, "years": {}}
        key = f"foresight.actual_over_published.{target}"
        res.add(f"{key}.deals", len(ratio), fmt_int(len(ratio)), "foresight.against_published", "deals with a published number that reached this age")
        res.add(f"{key}.median", got["median"], fmt_num(got["median"], 2), "foresight.against_published", "actual net loss over the published assumption at the same age, middle deal")
        res.add(f"{key}.median_words", got["median"], fmt_pct(got["median"], 0), "foresight.against_published", "the same as a share")
        res.add(f"{key}.above", got["above"], fmt_int(got["above"]), "foresight.against_published", "deals where losses ran above the published assumption")
        res.add(f"{key}.above_share", got["above"] / len(ratio), fmt_pct(got["above"] / len(ratio), 0), "foresight.against_published", "their share")
        if target == "end" and any(bought[d.deal] > 0 for d in who):
            # Santander's running total is after loans it bought back once they were charged off.
            other = np.array([(d.at(d.last) + bought[d.deal]) / d.curve[min(d.last, LONGEST)] for d in who])
            got["buybacks"] = {"deals": int(sum(bought[d.deal] > 0 for d in who)), "median": float(np.median(other)), "above": int((other > 1).sum())}
            res.add(f"{key}.buybacks.deals", got["buybacks"]["deals"], fmt_int(got["buybacks"]["deals"]), "foresight.against_published", "deals whose running total is after loans bought back once charged off")
            res.add(f"{key}.buybacks.median", got["buybacks"]["median"], fmt_num(got["buybacks"]["median"], 2), "foresight.against_published", "the middle ratio with those loans counted as losses")
            res.add(f"{key}.buybacks.median_words", got["buybacks"]["median"], fmt_pct(got["buybacks"]["median"], 0), "foresight.against_published", "the same as a share")
            res.add(f"{key}.buybacks.above", got["buybacks"]["above"], fmt_int(got["buybacks"]["above"]), "foresight.against_published", "deals above the published assumption with those loans counted as losses")
        for what, value in (("lenders", lambda d: names[d.deal]), ("years", lambda d: str(d.sold.year))):
            keys = np.array([value(d) for d in who])
            for k in sorted(set(keys)):
                part = ratio[keys == k]
                got[what][k] = {"deals": len(part), "median": float(np.median(part)), "above": int((part > 1).sum())}
                res.add(f"{key}.{what}.{slug(k)}.median", got[what][k]["median"], fmt_num(got[what][k]["median"], 2), "foresight.against_published", "actual over published, middle deal")
                res.add(f"{key}.{what}.{slug(k)}.median_words", got[what][k]["median"], fmt_pct(got[what][k]["median"], 0), "foresight.against_published", "the same as a share")
                res.add(f"{key}.{what}.{slug(k)}.deals", len(part), fmt_int(len(part)), "foresight.against_published", "deals")
                res.add(f"{key}.{what}.{slug(k)}.above", got[what][k]["above"], fmt_int(got[what][k]["above"]), "foresight.against_published", "deals above the published number")
        out[target] = got
    return out


def at_the_latest_report(res: Results, book: dict[str, Deal]) -> dict:
    """Losses to date over the published number for the same age, finished deals and running ones alike, by year of sale."""
    rows = [(str(d.sold.year), d.at(d.last) / number) for d in book.values() if d.curve is not None and d.last >= SETTLED and (number := d.curve[min(d.last, LONGEST)]) > 0]
    t = pd.DataFrame(rows, columns=["year", "ratio"])
    add = lambda key, value, text, note: res.add(f"foresight.now.{key}", value, text, "foresight.at_the_latest_report", note)
    out = {"deals": len(t), "above": int((t.ratio > 1).sum()), "years": {}}
    add("least_months", SETTLED, fmt_int(SETTLED), "months of reports a deal needs to be set against its number")
    add("deals", out["deals"], fmt_int(out["deals"]), "deals with a published number and that many months"), add("above", out["above"], fmt_int(out["above"]), "how many had lost more than the number for their age at their latest report")
    for year, part in t.groupby("year"):
        got = out["years"][year] = {"deals": len(part), "above": int((part.ratio > 1).sum()), "median": float(part.ratio.median())}
        add(f"years.{year}.deals", got["deals"], fmt_int(got["deals"]), f"deals sold in {year}"), add(f"years.{year}.above", got["above"], fmt_int(got["above"]), "how many had lost more than the number for their age")
        add(f"years.{year}.median", got["median"], fmt_num(got["median"], 2), "losses to date over the number for the same age, middle deal"), add(f"years.{year}.median_words", got["median"], fmt_pct(got["median"], 0), "the same as a share")
    return out


# --------------------------------------------------------------------- updating with early results
ENOUGH = 10                                        # earlier deals with a known answer before a weight is picked from them


def updated(curve: np.ndarray, actual: float, month: int, age: int, weight: float) -> float:
    """Losses so far, plus the forecast for the months left times a factor between 1 and the deal's own ratio."""
    so_far = float(curve[month])
    ratio = actual / so_far if so_far > 1e-5 else 1.0
    return actual + (float(curve[age]) - so_far) * (1 + weight * (max(ratio, 0.0) - 1))


def updates(res: Results, book: dict[str, Deal], rows: pd.DataFrame) -> dict:
    """The average miss at the sale, and once 6 and 12 months of the deal's own results are in."""
    fitted = model_curves(book)
    every = {d.deal: curves(book, d, fitted.get(d.deal)) for d in book.values()}
    out = {}
    for target in ("24", "36"):
        age = int(target)
        scored = rows[(rows.target == target) & rows.scored]
        if len(scored) < 5:
            continue
        lines = {k: {"0": float((scored[k] - scored.actual).abs().mean())} for k in "abcd"}
        for month in config.UPDATE_MONTHS:
            known = {}                                            # forecast -> [(day the answer was public, misses by weight)]
            for k in "abcd":
                known[k] = []
                for d in book.values():
                    c, now, then = every[d.deal][k], d.at(month), d.at(age)
                    if c is not None and now is not None and then is not None and d.last >= age:
                        day = d.filed[int(np.searchsorted(d.age, age))]
                        known[k].append((day, [abs(updated(c, now, month, age, w) - then) for w in config.SHRINK_GRID]))
            for k in "abcd":
                misses, picked = [], []
                for r in scored.itertuples():
                    d = book[r.deal]
                    today = d.filed[int(np.searchsorted(d.age, month))]
                    past = [m for day, m in known[k] if day <= today]
                    if len(past) < ENOUGH:                         # too few of its own, so it borrows from (b)
                        past = [m for day, m in known["b"] if day <= today]
                    w = config.SHRINK_GRID[int(np.argmin(np.mean(past, axis=0)))] if len(past) >= ENOUGH else 0.5
                    now = d.at(month)
                    misses.append(abs(updated(every[r.deal][k], now, month, age, w) - r.actual) if now is not None else np.nan)
                    picked.append(w)
                lines[k][str(month)] = float(np.nanmean(misses))
                lines[k][f"weight_{month}"] = float(np.mean(picked))
        for k in "abcd":
            for m in ("0", *map(str, config.UPDATE_MONTHS)):
                res.add(f"foresight.updates.{target}.{k}.month{m}", lines[k][m], fmt_points(lines[k][m], 2), "foresight.updates", f"{NAMES[k]}: average miss at month {target}, forecast made with {m} months of results")
        out[target] = {"deals": len(scored), "lines": lines}
    return out
