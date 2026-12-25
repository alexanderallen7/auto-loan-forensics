"""The independent check: how every loan ended, one lender's survival curves and the scorecard, worked out again in R.

Python hands R the records as the lenders filed them, R does everything after that by itself
(validation/*.R), and this module compares the two. What goes to R holds single loans, stays in the data
folder and is deleted afterwards. What is kept, in validation/results, is counts, curves, weights and scores.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, groups
from .ingest import loans as L
from .ingest import rules as R
from .results import Results, fmt_int, fmt_num, fmt_pct
from .risk import frame as F, scorecard as S

CODE = config.ROOT / "validation"
KEPT = CODE / "results"
WORK = config.DATA / "validation"
MONTH_COLUMNS = ("loan", "month", "balance", "principal", "chargeoff", "repurchase", "days_late", "zero_code")
LOAN_COLUMNS = ("opening", "late", "score")
ENDING_COLUMNS = ("ending", "month", "event", "age")
LENDER = "santander-drive"                         # whose curves are kept: the lender with the most subprime loans
AT_ONCE = 2                                        # programs in R at the same time, for the sake of memory


def rscript() -> Path | None:
    """R's command line program, on the path or where the Windows installer puts it."""
    found = shutil.which("Rscript")
    if found:
        return Path(found)
    folder = Path(os.environ.get("ProgramFiles", "")) / "R"
    return max(folder.glob("R-*/bin/Rscript.exe"), default=None) if folder.is_dir() else None


def write_columns(path: Path, columns: dict, names: tuple[str, ...], kind=np.int32) -> None:
    with open(path, "wb") as f:
        for name in names:
            np.asarray(columns[name]).astype(kind).tofile(f)


def read_columns(path: Path, names: tuple[str, ...], kind=np.int32) -> dict[str, np.ndarray]:
    return dict(zip(names, np.fromfile(path, kind).reshape(len(names), -1)))


def outcomes(event: np.ndarray, age: np.ndarray) -> pd.DataFrame:
    """Of the loans in a group, the share charged off, paid off and still open by each month. `event` is 1 for a
    charge-off, 2 for a payoff and 0 for a loan last seen open at that age, which leaves the count afterwards."""
    last = int(age.max())
    left = np.bincount(age, minlength=last + 1)
    at_risk = left[::-1].cumsum()[::-1][1:]
    off, paid = (np.bincount(age[event == k], minlength=last + 1)[1:] / at_risk for k in (1, 2))
    still = np.cumprod(1 - off - paid)
    before = np.concatenate([[1.0], still[:-1]])
    return pd.DataFrame({"age": np.arange(1, last + 1), "at_risk": at_risk, "charged_off": np.cumsum(before * off), "paid_off": np.cumsum(before * paid), "open": still})


def _inputs(names: list[str]) -> pd.DataFrame:
    """How the scorecard is laid out: each input's bins, one more for a missing value, and the direction set for it."""
    rows = []
    for name in names:
        kind = name if name in ("state", "lender") else "bins"
        edges, direction = ((), 0) if kind != "bins" else S.BINS[name]
        values = {"state": len(F.STATES), "lender": len(F.LENDERS)}.get(kind, len(edges) + 1)
        rows.append({"input": name, "kind": kind, "count": S.bins_of(name), "values": values, "direction": direction, "edges": ";".join(str(e) for e in edges)})
    return pd.DataFrame(rows)


def hand_over_sample(folder: Path, names: list[str], loans: F.Loans, sold: list, public: list[tuple[np.ndarray, np.ndarray]]) -> None:
    """The training sample, with the day each deal's loan files became public and the age each brought it to. What
    was known on a given day is left for R to work out."""
    _inputs(names).to_csv(folder / "inputs.csv", index=False)
    pd.DataFrame({"sold": [str(d)[:10] for d in sold], "loans": np.bincount(loans.deal, minlength=len(sold))}).to_csv(folder / "sample.csv", index=False)
    pd.DataFrame([{"deal": i, "sold": str(day)[:10], "filed": str(f), "age": int(a)} for i, (day, (filed, ages)) in enumerate(zip(sold, public)) for f, a in zip(filed, ages)],
                 columns=["deal", "sold", "filed", "age"]).to_csv(folder / "public.csv", index=False)
    write_columns(folder / "sample.whole.bin", {"deal": loans.deal, "event": loans.event, "age": loans.age}, ("deal", "event", "age"))
    for n in names:                                                         # a file for each, so that R can hold one at a time
        write_columns(folder / f"sample.{n}.bin", {n: loans.x[:, F.AT[n]]}, (n,), np.float32)


def hand_over_test(folder: Path, names: list[str], deal: str, loans: F.Loans, fresh: np.ndarray) -> None:
    """One deal to be scored: its inputs, what became of each loan, and which loans had not been in a deal before."""
    write_columns(folder / f"{deal}.whole.bin", {"event": loans.event, "age": loans.age, "fresh": fresh}, ("event", "age", "fresh"))
    write_columns(folder / f"{deal}.inputs.bin", {n: loans.x[:, F.AT[n]] for n in names}, tuple(names), np.float32)


def weights(card: S.Scorecard) -> pd.DataFrame:
    """Python's weights, a row per bin."""
    return pd.DataFrame([{"input": name, "bin": k, "effect_off": float(card.off[1][card.level[j, k]]), "effect_paid": float(card.paid[1][card.plain[j, k]])}
                         for j, name in enumerate(card.names) for k in range(card.sizes[j])])


def beside(r: pd.DataFrame, python: pd.DataFrame) -> pd.DataFrame:
    """R's and Python's weights for every bin that has loans in it."""
    both = r.merge(python, on=["input", "bin"], how="outer", validate="one_to_one")
    assert not both[["off", "effect_off"]].isna().any().any(), "a bin is missing on one side"
    both = both[both.loan_periods > 0].reset_index(drop=True)
    return both.assign(gap_off=both.off - both.effect_off, gap_paid=both.paid - both.effect_paid)


def run_r(script: str, *args) -> str:
    done = subprocess.run([str(rscript()), "--vanilla", str(CODE / script), *map(str, args)], capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{script} stopped: {done.stderr[-2000:]}")
    return done.stdout


def hand_over_deal(folder: Path, deal: str, first_months: int) -> dict:
    """One deal's records as the lender filed them, before any of this project's rules."""
    months = pq.read_table(L.RAW_MONTHS / f"{deal}.parquet", columns=list(MONTH_COLUMNS))
    loans = pq.read_table(L.RAW_LOANS / f"{deal}.parquet", columns=["opening_balance", "days_late_0", "score"]).to_pandas()
    write_columns(folder / f"{deal}.months.bin", {k: months[k].to_numpy() for k in MONTH_COLUMNS}, MONTH_COLUMNS)
    write_columns(folder / f"{deal}.loans.bin", {"opening": loans.opening_balance.to_numpy(), "late": loans.days_late_0.fillna(0).to_numpy(),
                                                 "score": loans.score.fillna(0).clip(0, 9999).to_numpy()}, LOAN_COLUMNS)
    return {"deal": deal, "loans": len(loans), "records": months.num_rows, "months": R.notes_of(deal)["months"], "first_months": first_months}


def side_by_side(r: dict, p: pd.DataFrame, months: int, first_months: int) -> pd.DataFrame:
    """What became of each loan and at what age, by R and by Python. A loan with no balance at the cutoff was never
    in the deal. `apart` marks a loan the two follow to a different end or for a different time."""
    event, age = F.outcome(p.ending.to_numpy(), p.end_month.to_numpy(), p.last_month.to_numpy(), months, first_months)
    t = pd.DataFrame({"event": event.astype(int), "age": age.astype(int), "r_event": r["event"], "r_age": r["age"], "band": groups.score_band(p.score.fillna(0).to_numpy(float))})
    t["apart"] = (t.event != t.r_event) | (t.age != t.r_age)
    return t[p.opening_balance.to_numpy() > 0].reset_index(drop=True)


def curves_beside(r: pd.DataFrame, loans: pd.DataFrame) -> pd.DataFrame:
    """R's curves next to the ones Python counts, for every loan together and by credit score."""
    parts = [("all", loans), *((groups.name("score_band", b), g) for b, g in loans.groupby("band"))]
    mine = pd.concat([outcomes(g.event.to_numpy(), g.age.to_numpy()).assign(group=name) for name, g in parts])
    t = r.merge(mine, on=["group", "age"], how="outer", suffixes=("_r", "_python"), validate="one_to_one")
    assert (t.at_risk_r == t.at_risk_python).all(), "a different number of loans at risk"
    gap = np.maximum((t.charged_off_r - t.charged_off_python).abs(), (t.paid_off_r - t.paid_off_python).abs())
    out = pd.DataFrame({"group": t.group, "age": t.age, "at_risk": t.at_risk_r.astype(float), "r_charged_off": t.charged_off_r, "python_charged_off": t.charged_off_python,
                        "r_paid_off": t.paid_off_r, "python_paid_off": t.paid_off_python, "gap": gap})
    few = out.at_risk < config.MIN_GROUP
    out.loc[few, ["at_risk", "r_charged_off", "python_charged_off", "r_paid_off", "python_paid_off"]] = np.nan
    return out


def weights_beside(r: pd.DataFrame, python: pd.DataFrame) -> pd.DataFrame:
    """R's and Python's weights for the bins with loans in them. The gap is given for all of them, and the weights
    themselves where at least 30 loans are behind them."""
    t = beside(r, python)
    out = pd.DataFrame({"input": t.input, "bin": t.bin, "loans": t.loans.astype(float), "loan_periods": t.loan_periods.astype(float), "r_off": t.off, "python_off": t.effect_off, "gap_off": t.gap_off,
                        "r_paid": t.paid, "python_paid": t.effect_paid, "gap_paid": t.gap_paid})
    out.loc[t.loans < config.MIN_GROUP, ["loans", "loan_periods", "r_off", "python_off", "r_paid", "python_paid"]] = np.nan
    return out


def scores_beside(r: pd.DataFrame, python: pd.DataFrame) -> pd.DataFrame:
    """Each test deal's scores by both. Chances and log loss are averages per loan."""
    t = r.merge(python, on=["deal", "horizon"], how="outer", suffixes=("_r", "_python"), validate="one_to_one")
    assert (t.loans_r == t.loans_python).all() and (t.bad_r == t.bad_python).all(), "a different set of loans was scored"
    each = lambda column: t[column] / t.loans_r
    out = pd.DataFrame({"deal": t.deal, "horizon": t.horizon, "loans": t.loans_r.astype(float), "charged_off": t.bad_r.where(t.bad_r >= config.MIN_GROUP).astype(float),
                        "r_auc": t.auc_r, "python_auc": t.auc_python, "gap_auc": t.auc_r - t.auc_python})
    for name in ("expected", "log_loss"):
        out[f"r_{name}"], out[f"python_{name}"], out[f"gap_{name}"] = each(f"{name}_r"), each(f"{name}_python"), each(f"{name}_r") - each(f"{name}_python")
    return out


def keep(name: str, t: pd.DataFrame) -> None:
    """A table in validation/results. Gaps are written in powers of ten, because most of them are tiny."""
    KEPT.mkdir(parents=True, exist_ok=True)
    t = t.copy()
    for c in t:
        if c == "gap" or c.startswith("gap_"):
            t[c] = [None if v != v else f"{v:.1e}" for v in t[c].astype(float)]
        elif t[c].dtype == float:
            t[c] = [None if v != v else f"{v:.0f}" if c in ("loans", "loan_periods", "at_risk", "charged_off") else f"{v:.6g}" for v in t[c]]
    t.to_csv(KEPT / f"{name}.csv", index=False, lineterminator="\n")


def all_endings(deals: pd.DataFrame, say=print) -> None:
    """How every loan ended, for every lender, and the curves of one."""
    def one(lender: str) -> dict:
        folder = WORK / lender
        folder.mkdir(parents=True, exist_ok=True)
        part = deals[deals.lender == lender].sort_values(["sold", "deal"])
        given = pd.DataFrame([hand_over_deal(folder, d.deal, int(d.first_months)) for d in part.itertuples()])
        given.to_csv(folder / "deals.csv", index=False)
        run_r("survival.R", folder)
        loans = []
        for d in given.itertuples():
            told = pq.read_table(R.LOANS / f"{d.deal}.parquet", columns=["ending", "end_month", "last_month", "opening_balance", "score"]).to_pandas()
            loans.append(side_by_side(read_columns(folder / f"{d.deal}.endings.bin", ENDING_COLUMNS), told, d.months, d.first_months))
        every = pd.concat(loans, ignore_index=True)
        if lender == LENDER:
            keep("curves", curves_beside(pd.read_csv(folder / "curves.csv"), every))
        shutil.rmtree(folder)
        say(f"rcheck: {lender}: {int(every.apart.sum()):,} of {len(every):,} loans end differently in R")
        return {"lender": lender, "deals": len(part), "loans": float(len(every)), "apart": int(every.apart.sum())}
    with ThreadPoolExecutor(AT_ONCE) as pool:
        keep("endings", pd.DataFrame(list(pool.map(one, sorted(set(deals.lender))))))


def whole_scorecard(deals: pd.DataFrame, say=print) -> None:
    """The scorecard at every refit date, from the same sample of loans, and its scores on the deals sold after each."""
    from .risk import study as T
    folder = WORK / "scorecard"
    folder.mkdir(parents=True, exist_ok=True)
    pool = T.prepare(deals[deals.reconciles].sort_values(["sold", "deal"]).reset_index(drop=True))
    hand_over_sample(folder, S.FULL, pool.loans, list(pool.deals.sold), pool.public)
    tests, d = [], pool.deals
    for day in T.refits():
        for r in d[(d.sold >= day) & (d.sold < T.half_year_after(day)) & d.public_at_sale & (d.age >= min(config.HORIZONS))].itertuples():
            loans = F.load(r.deal, 0, r.first_months, r.cutoff)
            scored = pq.read_table(T.OUT / "risk" / f"{r.deal}.parquet", columns=["loan", "fresh"])
            assert np.array_equal(scored["loan"].to_numpy(), loans.loan), f"{r.deal}: the stored scores are for other loans"
            hand_over_test(folder, S.FULL, r.deal, loans, scored["fresh"].to_numpy())
            tests.append({"deal": r.deal, "day": day, "age": r.age, "loans": len(loans)})
    pd.DataFrame(tests).to_csv(folder / "tests.csv", index=False)
    say(f"rcheck: {len(pool.loans):,} loans and {len(tests)} deals to score handed over")
    del pool, d, loans

    def one(day) -> tuple[pd.DataFrame, pd.DataFrame]:
        say("rcheck: " + run_r("scorecard.R", folder, day).strip())
        python = pd.DataFrame(json.loads((T.OUT / f"model_{day}.json").read_text(encoding="utf-8"))["scorecard"])[["input", "bin", "effect_off", "effect_paid"]]
        weight = weights_beside(pd.read_csv(folder / f"effects_{day}.csv"), python)
        told = pq.read_table(T.OUT / f"scores_{day}.parquet", filters=[("model", "=", "scorecard"), ("part", "=", "all")]).to_pandas()
        scored = scores_beside(pd.read_csv(folder / f"scores_{day}.csv"), told)
        apart = {}
        for deal in scored.deal.unique():
            theirs = pq.read_table(T.OUT / "risk" / f"{deal}.parquet", columns=["risk_scorecard"])["risk_scorecard"].to_numpy()
            apart[deal] = float(np.abs(np.fromfile(folder / f"{deal}.risk.bin", np.float32) - theirs).max())
        scored["gap_any_loan"] = scored.deal.map(apart)
        weight.insert(0, "day", str(day)), scored.insert(0, "day", str(day))
        return weight, scored
    with ThreadPoolExecutor(AT_ONCE) as runs:
        done = list(runs.map(one, T.refits()))
    keep("weights", pd.concat([w for w, _ in done]))
    keep("scores", pd.concat([x for _, x in done]))


def compute(deals: pd.DataFrame, say=print) -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    all_endings(deals, say)
    whole_scorecard(deals, say)
    shutil.rmtree(WORK)


def tiny(x: float) -> str:
    """0.0000136 as 0.00001. A gap this small is shown to its first digit, and one under a millionth as that."""
    if 0 < x < 9.5e-7:
        return "under 0.000001"
    return "0" if x == 0 else np.format_float_positional(float(f"{x:.0e}"), trim="-")


def register(res: Results) -> None:
    """The numbers of the check, from the stored tables, so that they can be checked where R is not installed."""
    ends, curve, weight, scored = (pd.read_csv(KEPT / f"{n}.csv") for n in ("endings", "curves", "weights", "scores"))
    res.drop_prefix("validation.")
    add = lambda key, value, text, note: res.add(f"validation.{key}", value, text, "rcheck.register", note)
    n, apart = int(ends.loans.sum()), int(ends.apart.sum())
    add("endings.lenders", len(ends), fmt_int(len(ends)), "lender programs whose loans were followed again in R")
    add("endings.loans", n, fmt_int(n), "loans followed again in R"), add("endings.apart", apart, fmt_int(apart), "loans R follows to a different end or a different month")
    add("endings.same", 1 - apart / n, fmt_pct(1 - apart / n, 3), "loans that end the same way in the same month")
    add("endings.lenders_same", int((ends.apart == 0).sum()), fmt_int((ends.apart == 0).sum()), "lender programs where every loan does")
    own = ends.set_index("lender").loc[LENDER]
    add("curves.loans", int(own.loans), fmt_int(own.loans), "loans behind the survival curves"), add("curves.deals", int(own.deals), fmt_int(own.deals), "deals behind the survival curves")
    add("curves.months", int(curve.age.max()), fmt_int(curve.age.max()), "months the survival curves run")
    add("curves.worst_gap", float(curve.gap.max()), tiny(100 * curve.gap.max()) + " points", "largest gap between R's curves and Python's, at any month in any score group")
    add("weights.refits", int(weight.day.nunique()), fmt_int(weight.day.nunique()), "dates the scorecard was fit again in R")
    add("weights.count", len(weight), fmt_int(len(weight)), "weights compared, over all of those dates")
    for k, words in (("off", "charge-offs"), ("paid", "payoffs")):
        add(f"weights.worst_gap_{k}", float(weight[f"gap_{k}"].abs().max()), tiny(weight[f"gap_{k}"].abs().max()), f"largest gap in a weight for {words}, in log odds")
    first = scored[scored.horizon == min(config.HORIZONS)]
    add("scores.deals", int(first.deal.nunique()), fmt_int(first.deal.nunique()), "test deals scored again in R")
    add("scores.loans", int(first.loans.sum()), fmt_int(first.loans.sum()), "loans in them with a known outcome at 24 months")
    for side in ("r", "python"):
        add(f"scores.auc_{side}", float(first[f"{side}_auc"].mean()), fmt_num(first[f"{side}_auc"].mean(), 3), f"average AUC inside a deal at 24 months, {'R' if side == 'r' else 'Python'}")
    add("scores.worst_gap_auc", float(scored.gap_auc.abs().max()), tiny(scored.gap_auc.abs().max()), "largest gap in a deal's AUC")
    add("scores.worst_gap_expected", float(scored.gap_expected.abs().max()), tiny(100 * scored.gap_expected.abs().max()) + " points", "largest gap in a deal's average chance of a charge-off")
    add("scores.worst_gap_loan", float(scored.gap_any_loan.max()), tiny(100 * scored.gap_any_loan.max()) + " points", "largest gap in any one loan's chance of a charge-off")
