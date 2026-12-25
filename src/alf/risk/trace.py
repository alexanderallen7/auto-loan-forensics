"""Why the ranking of loans looks as good as it does (docs/plan.md, section 10).

The plan treats an AUC above 0.80 inside a deal as a bug until it has been traced. If something from
after the sale had reached the inputs, three things would show: the model would lean on the inputs that
change with time, it would be best at the charge-offs that come right after the sale, and the gain would
turn up in every kind of pool. This step looks for each of them on the test deals.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from ..ingest import loans as L
from ..ingest import rules as R
from ..results import Results, fmt_int, fmt_num
from . import frame as F, hazard, score as S, study
from .boosted import Boosted
from .frame import AT

HORIZON = 24
LOANS = 20_000                                    # at most this many from each test deal
MOVING = ("days_late", "left_share", "months_left", "since_made")          # what changes as a loan is paid
# What is stored about a loan from the file that was public at the sale. Every other column has something from later files in it.
FROM_THE_SALE = {"loan", "originator", "made_month", "amount", "term", "maturity_month", "rate", "interest_type", "rate_type", "first_payment_month", "underwritten", "payment_type",
                 "subvented", "make", "model", "new_used", "model_year", "vehicle_type", "vehicle_value", "value_source", "score_type", "score", "income_check", "job_check", "co_borrower",
                 "pti", "state", "asset", "months_left_0", "payment_0", "in_launch_file", "launch_balance", "launch_days_late"}
WHEN = (("1 to 6", 0, 6), ("7 to 12", 6, 12), ("13 to 24", 12, 24))        # months after the cutoff


def stored(day: str) -> Boosted:
    """The gradient boosting model as it was fitted at one refit."""
    off, paid = (lgb.Booster(model_file=str(study.OUT / f"boosted_{k}_{day}.txt")) for k in ("off", "paid"))
    model = Boosted([n for n in off.feature_name() if n != "period"], {}, 0)
    model.off, model.paid, model.last = off, paid, json.loads((study.OUT / f"model_{day}.json").read_text())["periods"]
    return model


def risk_by(model: Boosted, loans: F.Loans, hide: tuple[str, ...] = ()) -> np.ndarray:
    """The chance of a charge-off within the horizon. A hidden input is blank for every loan, so it cannot rank them."""
    x = loans.x.copy()
    x[:, [AT[n] for n in hide]] = np.nan
    periods = HORIZON // config.PERIOD_MONTHS
    by_end, _ = hazard.follow(*model.chances(x, periods), np.ones((len(x), periods), np.float32))
    return by_end[:, -1]


def enough(bad: np.ndarray) -> bool:
    return min(int(bad.sum()), int((~bad).sum())) >= S.MIN_EVENTS


def inside(bad: np.ndarray, risk: np.ndarray, cell: np.ndarray) -> float:
    """The AUC among loans in the same cell, weighted by the pairs each cell has."""
    top = bottom = 0.0
    for c in np.unique(cell):
        at = cell == c
        pairs = float(bad[at].sum()) * float((~bad[at]).sum())
        if pairs:
            top, bottom = top + pairs * S.auc(bad[at], risk[at]), bottom + pairs
    return top / bottom if bottom else float("nan")


def filed_by_the_sale(deal) -> bool:
    """Whether a loan file the inputs come from was on the SEC's site on or before the day the deal was sold."""
    files = pq.read_table(L.FILES / f"{deal.deal}.parquet", columns=["role", "filed", "period"]).to_pylist()
    first = min(f["period"] for f in files if f["role"] == "month")
    return any(f["filed"] <= deal.sold and (f["role"] == "launch, used" or (f["role"] == "month" and f["period"] == first)) for f in files)


def nothing_later(deal) -> bool:
    """Whether a deal's inputs stay the same when every number from after the sale is replaced by a random one."""
    t = pq.read_table(R.LOANS / f"{deal.deal}.parquet")
    rng = np.random.default_rng(config.SEED)
    for i, name in enumerate(t.column_names):
        if name not in FROM_THE_SALE:
            made_up = rng.integers(1, 100, t.num_rows)
            if name == "opening_balance":                  # a loan that was gone by the cutoff is not in the deal
                made_up = np.where(t[name].to_numpy() > 0, made_up, 0)
            t = t.set_column(i, name, pa.array(made_up).cast(t[name].type))
    with tempfile.TemporaryDirectory() as folder:
        pq.write_table(t, Path(folder) / f"{deal.deal}.parquet")
        real, other = (F.load(deal.deal, 0, deal.first_months, deal.cutoff, LOANS, folder=f) for f in (None, Path(folder)))
    return np.array_equal(real.loan, other.loan) and np.array_equal(real.x, other.x, equal_nan=True) and np.array_equal(real.owed, other.owed)


def one(deal, model: Boosted, rng: np.random.Generator) -> dict:
    loans = F.load(deal.deal, 0, deal.first_months, deal.cutoff, LOANS)
    kept = pq.read_table(study.OUT / "risk" / f"{deal.deal}.parquet", columns=["loan", "fresh"])
    fresh = np.isin(loans.loan, kept["loan"].to_numpy()[kept["fresh"].to_numpy()])
    bad, known = F.label(loans.event, loans.age, HORIZON)
    loans, bad = loans.take(known & fresh), bad[known & fresh]
    row = {"deal": deal.deal, "group": deal.credit_group, "loans": len(loans), "bad": int(bad.sum()), "filed_by_the_sale": filed_by_the_sale(deal), "nothing_later": nothing_later(deal)}
    if not enough(bad):
        return row
    risk = risk_by(model, loans)
    row |= {"all": S.auc(bad, risk), "shuffled": S.auc(rng.permutation(bad), risk), "without_moving": S.auc(bad, risk_by(model, loans, MOVING))}
    row["without_days_late"] = S.auc(bad, risk_by(model, loans, ("days_late",)))
    on_time = np.nan_to_num(loans.x[:, AT["days_late"]]) == 0
    if enough(bad[on_time]):
        row["on_time"] = S.auc(bad[on_time], risk[on_time])
    for name, low, high in WHEN:
        then = bad & (loans.age > low) & (loans.age <= high)
        if enough(then):
            row[name] = S.auc(then[then | ~bad], risk[then | ~bad])
    points = loans.x[:, AT["score"]]
    band = np.where(np.isfinite(points), np.searchsorted(config.SCORE_EDGES[1:], np.nan_to_num(points), side="right"), -1)
    row["same_score"] = inside(bad, risk, band)
    top = np.isfinite(points)
    row["score_spread"] = float(np.percentile(points[top], 90) - np.percentile(points[top], 10)) if top.sum() >= 100 else np.nan
    return row


SHOWN = {"all": "as scored", "shuffled": "with each deal's outcomes shuffled among its loans", "without_days_late": "with days late at the cutoff hidden from the model",
         "without_moving": "with everything that changes as a loan is paid hidden: days late, share still owed, months left, months since it was made",
         "on_time": "among loans that were on time at the cutoff", "same_score": "among loans in the same credit score band",
         **{name: f"charge-offs in months {name}, against loans not charged off by month {HORIZON}" for name, _, _ in WHEN}}


def run(res: Results, deals: pd.DataFrame, say=print) -> dict:
    tests = deals[deals.deal.isin({p.stem for p in (study.OUT / "risk").glob("*.parquet")}) & (deals.age >= HORIZON)].sort_values(["sold", "deal"])
    rng, rows = np.random.default_rng(config.SEED + 11), []
    for day in study.refits():
        part = tests[(tests.sold >= day) & (tests.sold < study.half_year_after(day))]
        if len(part):
            model = stored(str(day))
            rows += [one(deal, model, rng) for deal in part.itertuples()]
            say(f"trace: {day}: {len(part)} deals")
    t = pd.DataFrame(rows)
    res.drop_prefix("trace.")
    add = lambda key, value, text, note: res.add(f"trace.{key}", value, text, "risk.trace.run", note)
    out = {"deals": len(t), "loans": int(t.loans.sum()), "filed_by_the_sale": int(t.filed_by_the_sale.sum()), "nothing_later": int(t.nothing_later.sum()), "above": int((t["all"] > config.TOO_GOOD_AUC).sum()), "rows": {}}
    add("deals", out["deals"], fmt_int(out["deals"]), "test deals traced"), add("loans", out["loans"], fmt_int(out["loans"]), f"loans, up to {fmt_int(LOANS)} from each deal")
    add("filed_by_the_sale", out["filed_by_the_sale"], fmt_int(out["filed_by_the_sale"]), "deals whose inputs come from a file that was public on or before the day of the sale")
    add("nothing_later", out["nothing_later"], fmt_int(out["nothing_later"]), "deals whose inputs stay the same when every number filed after the sale is replaced by a random one")
    for who, some in (("everyone", t), *((g, t[t.group == g]) for g in ("subprime", "near-prime", "prime"))):
        line = {}
        for column, note in SHOWN.items():
            got = some[column].dropna() if column in some else pd.Series(dtype=float)
            if len(got):
                line[column] = float(got.mean())
                add(f"{plain(who)}.{plain(column)}", line[column], fmt_num(line[column], 3), f"average AUC inside a deal, {'all test deals' if who == 'everyone' else who + ' pools'}, {note}")
        spread = some.score_spread.dropna()
        if len(spread):
            line["score_spread"] = float(spread.mean())
            add(f"{plain(who)}.score_spread", line["score_spread"], fmt_int(line["score_spread"]), "points between the 10th and the 90th percentile of credit scores inside a deal, on average")
        out["rows"][who] = {**line, "deals": len(some)}
    return out


def plain(text: str) -> str:
    return text.replace(" to ", "_to_").replace(" ", "_").replace("-", "_")
