"""How far the answers move when one lender is left out, when the scorecard gets the inputs it leaves out, or when a part of
the loss forecast is off (docs/model_validation.md).

The changes to the forecast are sizes picked to be easy to read: charge-offs a tenth more or less likely in every
period, payoffs a fifth faster or slower, and five more or fewer cents recovered on each dollar charged off.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .. import config, pricing
from .. import foresight as FS
from ..results import Results, fmt_int, fmt_num, fmt_pct, fmt_points, fmt_signed
from . import evidence as E
from . import frame as F
from . import hazard, study, trace
from .scorecard import FULL, Scorecard

CHANGES = {                                       # times the chance of a charge-off, times the chance of a payoff, added to the recovery rate
    "charge_offs_up": (1.1, 1.0, 0.0), "charge_offs_down": (0.9, 1.0, 0.0), "payoffs_up": (1.0, 1.2, 0.0), "payoffs_down": (1.0, 0.8, 0.0),
    "recoveries_up": (1.0, 1.0, 0.05), "recoveries_down": (1.0, 1.0, -0.05)}
WORDS = {"charge_offs_up": "charge-offs 10% more likely", "charge_offs_down": "charge-offs 10% less likely", "payoffs_up": "payoffs 20% more likely",
         "payoffs_down": "payoffs 20% less likely", "recoveries_up": "5 points more of each charge-off recovered", "recoveries_down": "5 points less of each charge-off recovered"}
LOANS = 10_000                                    # from each test deal, enough for a ratio
WATCH_AUC, WATCH_RATIO, WATCH_RANGE = 0.75, (0.75, 1.33), 0.60       # limits for the models in use, set after the results were known


def charged_off(off: np.ndarray, paid: np.ndarray, planned: np.ndarray) -> np.ndarray:
    """The balance expected to be charged off by the end of each period."""
    return np.cumsum(hazard.follow(off, paid, planned)[1].sum(0, dtype=float))


def ratios(off: np.ndarray, paid: np.ndarray, planned: np.ndarray) -> dict[str, np.ndarray]:
    """Charge-offs by the end of each period under each change, over the ones without it."""
    base = charged_off(off, paid, planned)
    return {name: charged_off(np.minimum(off * a, 1), np.minimum(paid * b, 1), planned) / base for name, (a, b, _) in CHANGES.items()}


def changed(forecast: float, ratio: float, recovered: float, change: str) -> float:
    """A net loss forecast with one part changed. It was made with a share `recovered` of each charge-off coming back."""
    return forecast * ratio * max(1 - recovered - CHANGES[change][2], 0) / (1 - recovered)


def leave_one_out(lender: np.ndarray, answer) -> dict[str, float]:
    """The answer without each lender in turn. `answer` takes the deals to keep."""
    return {str(x): answer(lender != x) for x in np.unique(lender)}


def spread(res: Results, key: str, got: dict[str, float], names: dict[str, str], show, note: str) -> dict:
    low, high = min(got, key=got.get), max(got, key=got.get)
    out = {"low": got[low], "low_without": names[low], "high": got[high], "high_without": names[high], "same_side": bool(got[low] * got[high] > 0), "lenders": len(got)}
    add = lambda k, v, t, n: res.add(f"stress.without_one.{key}.{k}", v, t, "risk.stress.spread", n)
    for end, words in (("low", "smallest"), ("high", "largest")):
        add(end, out[end], show(out[end]), f"{note}, {words} with one lender left out"), add(f"{end}_without", out[f"{end}_without"], out[f"{end}_without"], "the lender left out")
    return out


def score_changes(res: Results, rows: pd.DataFrame, ratio: dict[str, dict[str, np.ndarray]], target: str, months: int) -> dict:
    """The average move in the loan model's forecast under each change, and the average miss after it."""
    out, at = {}, months // config.PERIOD_MONTHS - 1
    for change, words in WORDS.items():
        new = np.array([changed(r.d, ratio[r.deal][change][at], r.kept_back, change) for r in rows.itertuples()])
        out[change] = {"moves": float((new - rows.d).mean()), "error": float(np.abs(new - rows.actual).mean())}
        res.add(f"stress.{target}.{change}.moves", out[change]["moves"], fmt_points(out[change]["moves"], 2), "risk.stress.score_changes", f"average change in the loan model's forecast, {words}")
        res.add(f"stress.{target}.{change}.error", out[change]["error"], fmt_points(out[change]["error"], 2), "risk.stress.score_changes", f"average miss, {words}")
    return out


def watch(res: Results, half: np.ndarray, bad: np.ndarray, expected: np.ndarray, auc: np.ndarray) -> dict:
    """The limits the models are watched by from here on, and how many past half-years of sale would have broken them."""
    t = pd.DataFrame({"half": half, "bad": bad, "expected": expected, "auc": auc}).groupby("half").agg(bad=("bad", "sum"), expected=("expected", "sum"), auc=("auc", "mean"))
    ratio = t.bad / t.expected
    out = {"ratios": ratio.to_dict(), "tripped": int(((ratio < WATCH_RATIO[0]) | (ratio > WATCH_RATIO[1])).sum()), "auc_tripped": int((t.auc < WATCH_AUC).sum()), "half_years": len(t)}
    add = lambda k, v, text, note: res.add(f"stress.watch.{k}", v, text, "risk.stress.watch", note)
    add("auc", WATCH_AUC, fmt_num(WATCH_AUC, 2), "limit: the average AUC inside a deal"), add("range", WATCH_RANGE, fmt_pct(WATCH_RANGE, 0), "limit: the share of results that fall inside the forecast ranges")
    add("ratio_low", WATCH_RATIO[0], fmt_num(WATCH_RATIO[0], 2), "limit: charge-offs that happened over charge-offs expected"), add("ratio_high", WATCH_RATIO[1], fmt_num(WATCH_RATIO[1], 2), "the same, upper limit")
    add("half_years", len(t), fmt_int(len(t)), "half-years of sale with results at 24 months"), add("tripped", out["tripped"], fmt_int(out["tripped"]), "half-years whose charge-offs were outside the limits")
    add("auc_tripped", out["auc_tripped"], fmt_int(out["auc_tripped"]), "half-years whose AUC was under the limit")
    return out


def refit_with_every_input(deals: pd.DataFrame, say=print) -> pd.DataFrame:
    """The scorecard with every input the boosted model has, fit at each date and scored on the same loans as the others."""
    path, done = study.OUT / "every_input.parquet", sorted(study.OUT.glob("scores_*.parquet"))
    if path.exists() and all(p.stat().st_mtime < path.stat().st_mtime for p in done):
        return pq.read_table(path).to_pandas()
    pool, rows = study.prepare(deals[deals.reconciles]), []
    for day in study.refits():
        periods, off, paid = study.history(pool, day)
        use = periods > 0
        card = {"every_input": Scorecard(study.ALL_INPUTS).fit(pool.loans.x[use], periods[use], off[use], paid[use])}
        for r in pool.deals[(pool.deals.sold >= day) & (pool.deals.sold < study.half_year_after(day)) & pool.deals.public_at_sale & (pool.deals.age >= min(config.HORIZONS))].itertuples():
            told = pq.read_table(study.OUT / "risk" / f"{r.deal}.parquet", columns=["loan", "fresh"])
            rows += study.test_deal(card, r, told["loan"].to_numpy()[~told["fresh"].to_numpy()], {-1: 1.0})[0]
        say(f"stress: the scorecard with every input, {day}: {int(use.sum()):,} loans")
    pq.write_table(pa.Table.from_pylist(rows), path)
    return pd.DataFrame(rows)


def with_model(b: E.Board, name: str, rows: pd.DataFrame) -> E.Board:
    """The board with one more model on it, which must have been scored on the same loans."""
    t = rows[rows.part == "all"].set_index("deal").loc[list(b.deals.deal)]
    assert (t.loans.to_numpy() == b.loans).all() and (t.bad.to_numpy() == b.bad).all(), f"{name} was scored on other loans"
    kept = ("auc", "log_loss", "brier", "expected", "hist_bad", "hist_good", "hist_sum")
    line = {k: np.stack([np.asarray(v, getattr(b, k).dtype) for v in t[k]])[None] for k in kept}
    return replace(b, models=[*b.models, name], **{k: np.concatenate([getattr(b, k), line[k]]) for k in kept})


def every_input(res: Results, b: E.Board, draws: int = config.RETURN_DRAWS) -> dict:
    """What the scorecard gains from the two inputs it leaves out, and whether boosting would still have passed the plan's rule."""
    more, card, boosted = (b.models.index(m) for m in ("every_input", "scorecard", "boosted"))
    now, redrawn = E.metrics(b), E.metrics(b, pricing.redraws(np.zeros(len(b.deals)), draws, config.SEED + b.horizon))
    out = {"auc": float(now["auc"][more, 0]), "gain": float(now["auc"][more, 0] - now["auc"][card, 0])}
    add = lambda k, v, text, note: res.add(f"stress.every_input.{b.horizon}.{k}", v, text, "risk.stress.every_input", note)
    add("auc", out["auc"], fmt_num(out["auc"], 3), "AUC inside a deal of the scorecard with every input"), add("gain", out["gain"], f"{out['gain']:+.4f}", "the same less the scorecard as the study uses it")
    for metric, digits, words in (("auc", 3, "AUC inside a deal"), ("log_loss", 4, "log loss")):
        low, high = pricing.interval(redrawn[metric][boosted] - redrawn[metric][more])
        for part, value, end in (("", now[metric][boosted, 0] - now[metric][more, 0], ""), ("_low", low, ", lower end of the 95% interval"), ("_high", high, ", upper end")):
            out[f"boosted_{metric}{part}"] = float(value)
            add(f"boosted_{metric}{part}", float(value), f"{value:+.{digits}f}", f"gradient boosting less the scorecard with every input, {words}{end}")
    out["still_better"] = bool(out["boosted_auc_low"] > 0 and out["boosted_log_loss_high"] < 0)
    return out


def run(res: Results, deals: pd.DataFrame, rows: pd.DataFrame, say=print) -> dict:
    """`rows` is the table of forecasts made at the sale."""
    res.drop_prefix("stress.")
    names, out = dict(zip(deals.lender, deals.lender_name)), {"without_one": {}, "changes": {}}
    b = E.board(24, deals)
    one, two = b.models.index("boosted"), b.models.index("scorecard")

    def gap(metric: str):
        def answer(keep: np.ndarray) -> float:
            m = E.metrics(b, keep.astype(float))[metric][:, 0]
            return float(m[one] - m[two])
        return answer
    lender = b.deals.lender.to_numpy(str)
    res.add("stress.inputs", len(F.FEATURES), fmt_int(len(F.FEATURES)), "risk.stress.run", "facts about a loan the boosted model uses")
    res.add("stress.scorecard_inputs", len(FULL), fmt_int(len(FULL)), "risk.stress.run", "how many of them the scorecard uses")
    more = refit_with_every_input(deals, say)
    out["every_input"] = {str(h): every_input(res, with_model(E.board(h, deals), "every_input", more[more.horizon == h])) for h in config.HORIZONS}
    out["watch"] = watch(res, np.array([f"{d.year} {1 if d.month <= 6 else 2}" for d in b.deals.sold]), b.bad, b.expected[one], b.auc[one])
    for metric, digits, words in (("auc", 4, "AUC inside a deal, gradient boosting less scorecard"), ("log_loss", 5, "log loss, gradient boosting less scorecard")):
        out["without_one"][metric] = spread(res, metric, leave_one_out(lender, gap(metric)), names, lambda x: fmt_num(x, digits), words)
    out["without_one"]["scorecard_auc"] = spread(res, "scorecard_auc", leave_one_out(lender, lambda keep: float(E.metrics(b, keep.astype(float))["auc"][two, 0])), names, lambda x: fmt_num(x, 3), "the scorecard's AUC inside a deal")
    for target in ("24", "36"):
        some = rows[(rows.target == target) & rows.scored]
        miss = ((some.d - some.actual).abs() - (some.c - some.actual).abs()).to_numpy(float)
        out["without_one"][f"d_less_c_{target}"] = spread(res, f"d_less_c_{target}", leave_one_out(some.lender.to_numpy(str), lambda keep: float(miss[keep].mean())), names, fmt_signed,
                                                          f"the model's average miss less that of the lender's recent deals, month {target}")

    book = FS.load(deals[deals.reconciles])
    scored = rows[rows.target.isin(("24", "36")) & rows.scored]
    info, ratio, kept = deals.set_index("deal"), {}, {}
    for day in study.refits():
        mine = [d for d in scored.deal.unique() if day <= info.sold[d] < study.half_year_after(day)]
        model = trace.stored(str(day)) if mine else None
        for d in mine:
            loans = F.load(d, 0, int(info.first_months[d]), info.cutoff[d], sample=LOANS)
            periods = study.SHORT
            planned = hazard.scheduled(loans.owed, loans.x[:, F.AT["rate"]], loans.x[:, F.AT["months_left"]], periods)
            ratio[d], kept[d] = ratios(*model.chances(loans.x, periods), planned), FS.recovery_rate(book, book[d], day)
        say(f"stress: {day}: {len(mine)} deals")
    for target in ("24", "36"):
        some = scored[scored.target == target]
        out["changes"][target] = score_changes(res, some.assign(kept_back=some.deal.map(kept)), ratio, target, int(target))
    return out
