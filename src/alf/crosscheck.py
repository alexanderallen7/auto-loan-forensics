"""How this project's numbers compare with the lenders' own reports and with LoanTape's delinquency rates.

LoanTape builds its rates from the same SEC files, for 20 of the lenders and all of their deals. The rates
are used here and nowhere else.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes
from .groups import SCORE_NAMES
from .ingest import outside
from .ingest import rules as R
from .results import Results, fmt_big, fmt_int, fmt_pct, fmt_points

PRIME = SCORE_NAMES.index("660 to 699")             # their line between subprime and prime is 660, and so is an edge of the bands here
GROUPS = {"All": "all", "Prime": "prime", "Subprime": "subprime"}


def ours(deals: list[str]) -> pd.DataFrame:
    """The balance 30 and 60 or more days late, by calendar month and score group."""
    parts = []
    for deal in deals:
        t = pq.read_table(cubes.OUT / "late" / f"{deal}.parquet", columns=["month", "score_band", "bucket", "balance"]).to_pandas()
        t = t[(t.bucket >= 0) & (t.month > 0)]
        parts.append(t.assign(period=R.notes_of(deal)["first_period"] + t.month - 1))
    t = pd.concat(parts, ignore_index=True)
    t["group"] = np.where(t.score_band < 0, "Unscored", np.where(t.score_band >= PRIME, "Prime", "Subprime"))
    t = pd.concat([t, t.assign(group="All")])
    t["late_30"], t["late_60"] = t.balance.where(t.bucket >= 2, 0), t.balance.where(t.bucket >= 3, 0)
    out = t.groupby(["group", "period"])[["balance", "late_30", "late_60"]].sum()
    return out.assign(late_30=out.late_30 / out.balance, late_60=out.late_60 / out.balance, balance=out.balance / 100)


def loantape(res: Results, deals: list[str]) -> pd.DataFrame:
    """The two sets of rates side by side. A gap above half a point in any year gets looked into (docs/plan.md, section 6)."""
    theirs = pq.read_table(outside.BENCHMARK).to_pandas()
    theirs["period"] = [d.year * 12 + d.month - 1 for d in theirs.month]
    t = ours(deals).reset_index().merge(theirs, left_on=["group", "period"], right_on=["segment", "period"], suffixes=("", "_theirs"))
    t["year"] = t.period // 12
    add = lambda key, value, text, note: res.add(f"crosscheck.{key}", value, text, "crosscheck.loantape", note)
    for name, slug in GROUPS.items():
        g = t[t.group == name]
        for late in ("late_30", "late_60"):
            gap = g[late] - g[f"{late}_theirs"]
            yearly = (gap.groupby(g.year).mean()).abs()
            add(f"{slug}.{late}.average_gap", float(gap.abs().mean()), fmt_points(gap.abs().mean(), 2), f"average difference from LoanTape's rate, {name.lower()} loans, over {len(g)} months")
            add(f"{slug}.{late}.widest_year", float(yearly.max()), fmt_points(yearly.max(), 2), f"widest yearly average difference, in {int(yearly.idxmax())}")
    add("months", int(t.period.nunique()), fmt_int(t.period.nunique()), "months compared with LoanTape")
    return t


def reports(res: Results, checks: list[dict]) -> None:
    """How close the loan files come to the lenders' own monthly reports."""
    t = pd.DataFrame(checks)
    for key, words in (("charge_offs", "charge-offs"), ("net_loss", "net loss")):
        g = t[t[f"{key}_theirs"].notna() & t[f"{key}_ours"].notna() & (t[f"{key}_pass"].notna())]
        apart = (g[f"{key}_ours"] - g[f"{key}_theirs"]).abs() / g[f"{key}_theirs"].abs()
        add = lambda name, value, text, note: res.add(f"crosscheck.{key}.{name}", value, text, "crosscheck.reports", note)
        add("middle_gap", float(apart.median()), fmt_pct(apart.median(), 2), f"middle deal's difference in {words} between loan files and reports")
        add("ours", float(g[f"{key}_ours"].sum()), fmt_big(g[f"{key}_ours"].sum()), f"{words} in the loan files, deals checked")
        add("theirs", float(g[f"{key}_theirs"].sum()), fmt_big(g[f"{key}_theirs"].sum()), f"{words} in the monthly reports, same deals and months")
        add("deals", len(g), fmt_int(len(g)), f"deals whose {words} could be checked")


def run(res: Results, deals: pd.DataFrame, checks: list[dict]) -> pd.DataFrame:
    res.drop_prefix("crosscheck.")
    reports(res, checks)
    return loantape(res, list(deals.deal))
