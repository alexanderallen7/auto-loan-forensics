"""How this project's numbers compare with the lenders' own reports and with LoanTape's delinquency rates.

LoanTape builds its rates from the same SEC files, for 20 of the lenders and all of their deals. The rates
are used here and nowhere else.

Its totals fit a count that also takes in the file each lender puts up when it sells a deal, before any
payment is due. This project starts at the first month after. Those files hold about one loan in twenty and
almost nobody in them is late, so leaving them out makes the share that is late a little higher. The
comparison is made both ways.
"""
from __future__ import annotations

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes
from .groups import SCORE_NAMES, SCORE_OK
from .ingest import loans as L
from .ingest import outside
from .ingest import rules as R
from .results import Results, fmt_big, fmt_int, fmt_pct, fmt_points

STOPS, MATTERS = 0.9, 0.01                         # of the balance on cars taken back, shown with no days late; and beside what is shown as late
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


def sale_files(deals: list[str]) -> pd.DataFrame:
    """The same balances in the file each lender put up when it sold the deal, by the month that file is for."""
    paths = lambda folder: [str(folder / f"{d}.parquet").replace("\\", "/") for d in deals]
    con = duckdb.connect(config={"threads": 4, "memory_limit": "3GB"})
    return con.execute(f"""
        with shown as (select deal, max(period) period from read_parquet(?, union_by_name=true) where role = 'launch, used' and period is not null group by deal),
        loans as (select parse_filename(filename, true) deal, case when not coalesce({SCORE_OK}, false) then 'Unscored' when score >= 660 then 'Prime' else 'Subprime' end as "group",
                         launch_balance / 100.0 balance, coalesce(launch_days_late, 0) late
                  from read_parquet(?, filename=true, union_by_name=true) where in_launch_file and launch_balance > 0)
        select "group", period, sum(balance) balance, sum(case when late >= 30 then balance else 0 end) late_30, sum(case when late >= 60 then balance else 0 end) late_60
        from loans join shown using (deal) group by all""", [paths(L.FILES), paths(R.LOANS)]).df()


def loantape(res: Results, deals: list[str]) -> pd.DataFrame:
    """The two sets of rates side by side. A gap above half a point in any year gets looked into (docs/plan.md, section 6)."""
    theirs = pq.read_table(outside.BENCHMARK).to_pandas()
    theirs["period"] = [d.year * 12 + d.month - 1 for d in theirs.month]
    mine, first = ours(deals), sale_files(deals)
    first = pd.concat([first, first.assign(group="All")]).groupby(["group", "period"])[["balance", "late_30", "late_60"]].sum().reindex(mine.index, fill_value=0.0)
    for late in ("late_30", "late_60"):
        mine[f"{late}_their_way"] = (mine[late] * mine.balance + first[late]) / (mine.balance + first.balance)
    mine["balance_their_way"] = mine.balance + first.balance
    t = mine.reset_index().merge(theirs, left_on=["group", "period"], right_on=["segment", "period"], suffixes=("", "_theirs"))
    t["year"] = t.period // 12
    add = lambda key, value, text, note: res.add(f"crosscheck.{key}", value, text, "crosscheck.loantape", note)
    for name, slug in GROUPS.items():
        g = t[t.group == name]
        for late in ("late_30", "late_60"):
            for way, words in (("", ""), ("_their_way", ", counting the files put up at each sale as they appear to")):
                gap = g[late + way] - g[f"{late}_theirs"]
                yearly = (gap.groupby(g.year).mean()).abs()
                add(f"{slug}.{late}{way}.average_gap", float(gap.abs().mean()), fmt_points(gap.abs().mean(), 2), f"average difference from LoanTape's rate, {name.lower()} loans, over {len(g)} months{words}")
                add(f"{slug}.{late}{way}.widest_year", float(yearly.max()), fmt_points(yearly.max(), 2), f"widest yearly average difference, in {int(yearly.idxmax())}{words}")
        for way, words in (("", "this project's balance over theirs"), ("_their_way", "the same with the files put up at each sale")):
            share = float((g[f"balance{way}"] / g.balance_theirs).mean())
            add(f"{slug}.balance{way}", share, fmt_pct(share), f"{words}, {name.lower()} loans, average month")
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
    if "came_in" not in t:
        return
    add = lambda name, value, text, note: res.add(f"crosscheck.{name}", value, text, "crosscheck.reports", note)
    for kind, words in (("interest", "interest collected"), ("collected", "everything collected, on deals whose reports print no line for interest")):
        g = t[(t.came_in == kind) & (t.came_in_theirs > 0)]
        ours, theirs = float(g.came_in_ours.sum()), float(g.came_in_theirs.sum())
        add(f"{kind}.ours", ours, fmt_big(ours), f"{words}, loan files"), add(f"{kind}.theirs", theirs, fmt_big(theirs), f"{words}, monthly reports, same months")
        add(f"{kind}.deals", len(g), fmt_int(len(g)), f"deals compared on {words}")
        add(f"{kind}.gap", abs(ours / theirs - 1), fmt_pct(abs(ours / theirs - 1), 1), f"difference in {words}, share of the reports' total")
    g = t[t.principal_theirs > 0]
    ours, theirs = float(g.principal_ours.sum()), float(g.principal_theirs.sum())
    add("principal.ours", ours, fmt_big(ours), "principal borrowers paid, loan files"), add("principal.theirs", theirs, fmt_big(theirs), "principal borrowers paid, monthly reports, same months")
    add("principal.deals", len(g), fmt_int(len(g)), "deals compared on the principal borrowers paid"), add("principal.gap", abs(ours / theirs - 1), fmt_pct(abs(ours / theirs - 1), 2), "difference in the principal paid, share of the reports' total")
    share = float((t.money_missing * t.pool).sum() / t.pool.sum())
    add("missing.share", share, fmt_pct(share, 3), "loan balances with no payment, loss or buyback to show for them, share of every pool")
    add("missing.worst", float(t.money_missing.max()), fmt_pct(t.money_missing.max(), 2), "the same on the deal where it is largest, share of its pool")


def taken_back(res: Results, deals: pd.DataFrame) -> pd.DataFrame:
    """Loans that still show a balance after the car has been taken back. Some lenders go on counting the days they
    are late. Others stop, in the loan files and in the monthly reports, so their share of late loans reads low."""
    con = duckdb.connect(config={"threads": 4, "memory_limit": "2GB"})
    t = con.execute("""select parse_filename(filename, true) deal, sum(balance)::double balance, sum(case when days_late >= 60 then balance else 0 end)::double late,
                              sum(case when flags & 1 = 1 then balance else 0 end)::double back, sum(case when flags & 1 = 1 and days_late < 1 then balance else 0 end)::double uncounted,
                              count(distinct case when flags & 1 = 1 and days_late < 1 then loan end) loans
                       from read_parquet(?, filename=true) where balance > 0 group by 1""", [[str(R.MONTHS / f"{d}.parquet").replace("\\", "/") for d in deals.deal]]).df()
    t = t.merge(deals[["deal", "lender", "lender_name"]], on="deal").groupby(["lender", "lender_name"], as_index=False)[["balance", "late", "back", "uncounted", "loans"]].sum()
    t = t.assign(stops=(t.loans >= config.MIN_GROUP) & (t.uncounted > STOPS * t.back) & (t.uncounted > MATTERS * t.late), late_60=t.late / t.balance, uncounted=t.uncounted / t.balance)
    add = lambda key, value, text, note: res.add(f"crosscheck.taken_back.{key}", value, text, "crosscheck.taken_back", note)
    some = t[t.stops].sort_values("lender_name")
    names = list(some.lender_name)
    add("lenders", len(some), fmt_int(len(some)), "lenders whose loans show no days late once the car has been taken back")
    add("names", ",".join(some.lender), " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names), "those lenders")
    for r in some.itertuples():
        add(f"{r.lender}.uncounted", r.uncounted, fmt_pct(r.uncounted, 2), f"{r.lender_name}: balance of loans whose car has been taken back and that show no days late, share of balances over all months")
        add(f"{r.lender}.late_60", r.late_60, fmt_pct(r.late_60, 2), f"{r.lender_name}: balance shown 60 or more days late, share of balances over all months")
    if len(some):
        most = some.loc[(some.uncounted / some.late_60).idxmax()]
        add("most.name", most.lender_name, most.lender_name, "the lender where those loans are largest beside the ones shown as late")
        add("most.uncounted", most.uncounted, fmt_pct(most.uncounted, 2), "the same balance at that lender"), add("most.late_60", most.late_60, fmt_pct(most.late_60, 2), "what that lender shows 60 or more days late")
    return t


def run(res: Results, deals: pd.DataFrame, checks: list[dict]) -> pd.DataFrame:
    res.drop_prefix("crosscheck.")
    reports(res, checks)
    taken_back(res, deals)
    return loantape(res, list(deals.deal))
