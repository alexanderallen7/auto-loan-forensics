"""The data behind the Power BI report: the final tables dbt built, copied into powerbi/data/.

The report reads these files and nothing else. None of them has a row about a single loan, and every group
of loans in them started with at least 30. `prove` works out every figure the report opens with a second
time, from these files, and stops the build when one differs from the study's own number.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from . import config, jobs, returns, warehouse
from .foresight import SETTLED
from .overview import came_back
from .results import Results, fmt_big, fmt_int, fmt_pct, slug

OUT = config.ROOT / "powerbi" / "data"
DATABASE = warehouse.OUT / "auto_loans.duckdb"
DBT_FOLDER = config.ROOT / "dbt"
TABLES = ("dim_lender", "dim_credit_group", "dim_year_sold", "dim_deal", "dim_date", "dim_rate_band", "dim_score_band", "fct_deal_month", "fct_loan_group", "fct_group_cash", "fct_lender_cash")
# Cash by group and month is split between two months to the hundredth of a cent. Whole dollars are enough here.
CASH = ("money_out", "year_of_interest", "year_of_treasury", "paid", "recovered", "charged_off", "open_on_time", "open_late")
WHOLE_DOLLARS = {"fct_group_cash": CASH, "fct_lender_cash": CASH}
PLAIN = {"VARCHAR": "varchar", "DATE": "date", "DOUBLE": "double"}                  # everything else is a whole number


def dbt() -> str:
    """dbt lives in an environment of its own, because its packages and this project's do not agree."""
    for path in (config.ROOT / ".venv-dbt" / "Scripts" / "dbt.exe", config.ROOT / ".venv-dbt" / "bin" / "dbt"):
        if path.exists():
            return str(path)
    found = shutil.which("dbt")
    if not found:
        raise SystemExit("dbt is not installed. See requirements-dbt.txt")
    return found


def run_dbt(*words: str) -> None:
    """Run the dbt project on DuckDB, from the raw tables to the final ones, with its tests."""
    env = os.environ | {"DBT_PROFILES_DIR": str(DBT_FOLDER), "DBT_TARGET": "duckdb", "ALF_WAREHOUSE": warehouse.OUT.as_posix(), "ALF_DUCKDB": DATABASE.as_posix()}
    done = subprocess.run([dbt(), "--no-use-colors", *(words or ("build",))], cwd=DBT_FOLDER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    last = [line for line in done.stdout.splitlines() if "Done." in line]
    if done.returncode:
        raise SystemExit(done.stdout[-4000:] + done.stderr[-2000:])
    jobs.say("dbt: " + (last[-1].split("Done. ")[-1] if last else "done"))


def copy_tables(database: Path = DATABASE, out: Path = OUT) -> dict[str, int]:
    """Copy the final tables, with only the four types every version of Power BI reads from Parquet."""
    out.mkdir(parents=True, exist_ok=True)
    con, rows = duckdb.connect(str(database), read_only=True), {}
    for table in TABLES:
        columns = con.execute("select column_name, data_type from information_schema.columns where table_name = ? order by ordinal_position", [table]).fetchall()
        pick = []
        for name, kind in columns:
            kind = PLAIN.get(kind, "double" if kind.startswith("DECIMAL") else "bigint")
            pick.append(f"round({name})::bigint as {name}" if name in WHOLE_DOLLARS.get(table, ()) else f"{name}::{kind} as {name}")
        path = out / f"{table}.parquet"
        con.sql(f"copy (select {', '.join(pick)} from {table} order by all) to '{path.as_posix()}' (format parquet, compression zstd, compression_level 19)")
        rows[table] = con.sql(f"select count(*) from {table}").fetchall()[0][0]
    return rows


def smallest_groups(folder: Path = OUT) -> dict[str, int]:
    """The fewest loans behind any row that is shown."""
    con = duckdb.connect()
    one = lambda query: int(con.sql(query).fetchall()[0][0])
    return {"loan groups": one(f"select min(loans) from '{(folder / 'fct_loan_group.parquet').as_posix()}'"),
            "cash groups": one(f"select min(n) from (select sum(loans) n from '{(folder / 'fct_group_cash.parquet').as_posix()}' group by lender, credit_group, year_sold, rate_band, score_band)"),
            "lender cash groups": one(f"select min(n) from (select sum(loans) n from '{(folder / 'fct_lender_cash.parquet').as_posix()}' group by lender, credit_group, year_sold)")}


# ----------------------------------------------------------------------------------------- the proof
@dataclass
class Figure:
    """One number as the report shows it with nothing filtered."""
    page: str
    measure: str                                  # the measure's name in the report
    about: str                                    # the lender, deal, rate band or score band it is for
    value: float | None
    key: str                                      # its name in the results registry
    ours: bool = False                            # True when only the report has this number, so it is registered here


FLOORS = {"band": config.MIN_BAND_LOANS, "lender": 300}
LAST_BANDS = (99, -1)                             # "other" and "none", which the report leaves out of its rows


def _return(cash: pd.DataFrame, floor: int) -> float | None:
    """The yearly return, worked out the way the report does it: from cash by month, with a balance that is
    60 or more days late at the end counted at the group's own recovery rate."""
    if cash.loans.sum() < floor:
        return None
    by = cash.groupby("months_since_cutoff")[["money_out", "paid", "recovered", "charged_off", "open_on_time", "open_late"]].sum()
    by = by.reindex(range(int(by.index.max()) + 1), fill_value=0)
    lost = by.charged_off.sum()
    came_back = float(np.clip(by.recovered.sum() / lost, 0, 1)) if lost else 0.0
    back = by.paid + by.recovered + by.open_on_time + came_back * by.open_late
    return float(returns.yearly_return(np.array([by.money_out.sum()]), back.to_numpy(float)[None], first_age=0)[0])


def _pricing(cash: pd.DataFrame, floor: int) -> dict[str, float | None]:
    out, loans = cash.money_out.sum(), cash.loans.sum()
    earned, charged, treasury = _return(cash, floor), cash.year_of_interest.sum() / out, cash.year_of_treasury.sum() / out
    return {"return": earned, "charged": charged, "treasury": treasury, "cost": None if earned is None else charged - earned, "loans": loans, "charged_off_share": cash.charged_off_loans.sum() / loans}


def _share(top: float, bottom: float) -> float | None:
    return float(top / bottom) if bottom else None


def losses(part: pd.DataFrame, settled: set[str]) -> dict[str, float | None]:
    """A lender's or a deal's losses: against the pool, against the published numbers of the deals in `settled`, and how much of a
    charged-off balance came back."""
    planned, off, first = part[part.deal.isin(settled)], part.charged_off.sum(), part.sold_first.sum()
    return {"net": _share(part.net_loss.sum(), part.pool_sold.sum()), "against": _share(planned.net_loss.sum(), planned.planned_net_loss.sum()), "published": int(planned.deal.nunique()),
            "back": came_back(off, part.recovered.sum(), first)}


def figures(folder: Path = OUT) -> list[Figure]:
    """Every figure on the report's four pages as it opens, worked out from the report's own files."""
    read = lambda name: pd.read_parquet(folder / f"{name}.parquet")
    months, deals, lenders, groups, bands, whole = (read(n) for n in ("fct_deal_month", "dim_deal", "dim_lender", "fct_loan_group", "fct_group_cash", "fct_lender_cash"))
    days, rates, scores = read("dim_date"), read("dim_rate_band"), read("dim_score_band")
    done = days.month_end[days.most_deals_reported == "Yes"]
    latest = months.month_end[months.month_end.isin(done)].max()
    before = (pd.Timestamp(latest) - pd.DateOffset(years=1) + pd.offsets.MonthEnd(0)).date()
    settled = set(deals.deal[(deals.has_published_loss == "Yes") & (deals.months_since_cutoff >= SETTLED)])
    out: list[Figure] = []

    def late(part: pd.DataFrame, day) -> float | None:
        some = part[part.month_end == day]
        return _share(some.late_60_balance.sum(), some.loan_balance.sum())

    # The overview, and the total row of the lender table
    rate = lambda part: _share(part.year_of_interest.sum(), part.opening_balance.sum())
    all_losses, last, then = losses(months, settled), late(months, latest), late(months, before)
    page = "Overview"
    out += [Figure(page, "Deals", "all deals", months.deal.nunique(), "data.deals"), Figure(page, "Loans sold", "all deals", int(groups.loans.sum()), "data.loans"), Figure(page, "Pool sold", "all deals", float(months.pool_sold.sum()), "data.pool"),
            Figure(page, "Average rate", "all deals", rate(groups), "powerbi.all.rate", True), Figure(page, "Net loss so far", "all deals", float(months.net_loss.sum()), "data.net_loss"),
            Figure(page, "Net loss rate", "all deals", all_losses["net"], "powerbi.all.net_loss_share", True), Figure(page, "60+ days late", "all deals", last, "powerbi.all.late_60", True),
            Figure(page, "60+ days late a year earlier", "all deals", then, "powerbi.all.late_60_year_earlier", True), Figure(page, "Change in 60+ days late", "all deals", (last - then) * 100, "powerbi.all.late_60_change", True)]
    in_year = lambda end: float(months.net_loss[(months.month_end <= end) & (months.month_end > (pd.Timestamp(end) - pd.DateOffset(years=1) + pd.offsets.MonthEnd(0)).date())].sum())
    now, earlier = in_year(latest), in_year(before)
    out += [Figure(page, "Net loss in 12 months", "all deals", now, "powerbi.all.net_loss_12_months", True), Figure(page, "Net loss in the 12 months before", "all deals", earlier, "powerbi.all.net_loss_12_months_before", True),
            Figure(page, "Change in net loss", "all deals", now / earlier - 1, "powerbi.all.net_loss_change", True)]
    for kind, part in months.groupby("credit_group"):
        out.append(Figure(page, "60+ days late", kind, late(part, latest), f"powerbi.kind.{slug(kind)}.late_60", True))

    page = "Lenders"
    out += [Figure(page, "Loss against published", "all deals", all_losses["against"], "powerbi.all.against_published", True), Figure(page, "Deals set against published", "all deals", all_losses["published"], "powerbi.all.published_deals", True),
            Figure(page, "Recovery rate", "all deals", all_losses["back"], "powerbi.all.recovery_rate", True)]
    names = dict(zip(lenders.lender, lenders.lender_name))
    for lender, part in months.groupby("lender"):
        name, mine = names[lender], losses(part, settled)
        cash = _pricing(whole[whole.lender == lender], FLOORS["lender"]) if (whole.lender == lender).any() else {"return": None, "treasury": None}
        own, priced = f"powerbi.lender.{lender}", f"pricing.lender.{slug(name)}"
        out += [Figure(page, "Deals", name, part.deal.nunique(), f"lender.{lender}.deals"), Figure(page, "Pool sold", name, float(part.pool_sold.sum()), f"lender.{lender}.pool"),
                Figure(page, "Average rate", name, rate(groups[groups.lender == lender]), f"lender.{lender}.rate"), Figure(page, "Net loss rate", name, mine["net"], f"{own}.net_loss_share", True),
                Figure(page, "Loss against published", name, mine["against"], f"{own}.against_published", True), Figure(page, "Deals set against published", name, mine["published"] or None, f"{own}.published_deals", True), Figure(page, "60+ days late", name, late(part, latest), f"{own}.late_60", True),
                Figure(page, "60+ days late a year earlier", name, late(part, before) if late(part, latest) is not None or (part.month_end == before).any() else None, f"{own}.late_60_year_earlier", True),
                Figure(page, "Recovery rate", name, mine["back"], f"{own}.recovery_rate", True), Figure(page, "Return after losses", name, cash["return"], f"{priced}.return")]
        if cash["return"] is not None:
            out.append(Figure(page, "Return over Treasuries", name, round((cash["return"] - cash["treasury"]) * 100, 1) + 0.0, f"{own}.over_treasury", True))

    # One deal, for every deal it can be opened for
    page = "One deal"
    by_deal = dict(tuple(months.groupby("deal")))
    for d in deals.itertuples():
        mine, own, known = losses(by_deal[d.deal], settled), f"powerbi.deal.{d.deal}", f"deal.{d.deal}"
        blank = lambda x: None if x is None or x != x else float(x)
        out += [Figure(page, "Deal pool", d.deal_name, float(d.pool), f"{known}.pool"), Figure(page, "Deal average rate", d.deal_name, float(d.average_rate), f"{known}.rate"),
                Figure(page, "Deal average score", d.deal_name, blank(d.average_score), f"{known}.score"), Figure(page, "Net loss rate", d.deal_name, mine["net"], f"{known}.net_loss_share"),
                Figure(page, "Published loss over the deal's life", d.deal_name, blank(d.published_loss), f"{known}.published_life"),
                Figure(page, "Published loss by now", d.deal_name, blank(d.planned_net_loss / d.pool), f"{own}.published_by_now", True),
                Figure(page, "Loss against published", d.deal_name, mine["against"], f"{own}.against_published", True), Figure(page, "Recovery rate", d.deal_name, mine["back"], f"{own}.recovery_rate", True)]

    page = "Pricing"
    shown = {"return": "Return after losses", "charged": "Interest rate charged", "treasury": "Treasury yield", "cost": "Lost to unpaid loans", "loans": "Loans judged", "charged_off_share": "Share charged off"}
    for key, value in _pricing(whole, FLOORS["lender"]).items():
        out.append(Figure(page, shown[key], "all loans", value, f"pricing.all.{key}"))
    named = {"rate": rates[~rates.rate_band.isin(LAST_BANDS)], "score": scores[scores.score_band != 99]}
    for what, table in named.items():
        for r in table.itertuples():
            position, label = r[1], r[2]
            part = _pricing(bands[bands[f"{what}_band"] == position], FLOORS["band"])
            for key in ("return", "cost", "treasury") if what == "rate" else ("return",):
                out.append(Figure(page, shown[key], label, part[key], f"pricing.{what}.{slug(label.lower())}.{key}"))
    for (r, s), part in bands.groupby(["rate_band", "score_band"]):
        if r not in LAST_BANDS and s != 99:
            rate_name, score_name = rates.rate_band_name[rates.rate_band == r].iloc[0], scores.score_band_name[scores.score_band == s].iloc[0]
            out.append(Figure(page, "Return after losses", f"{rate_name}, score {score_name}", _return(part, FLOORS["band"]), f"pricing.score_by_rate.{slug(score_name.lower())}.{slug(rate_name)}.return"))
    return out


FIRST_DEAL = "santander-drive-2022-1"             # the deal its page opens on


def points(folder: Path = OUT) -> list[Figure]:
    """Every point on the report's line and column charts as it opens. They have no name in the registry."""
    read = lambda name: pd.read_parquet(folder / f"{name}.parquet")
    months, deals, days = read("fct_deal_month"), read("dim_deal").set_index("deal"), read("dim_date")
    done, out = set(days.month_end[days.most_deals_reported == "Yes"]), []
    for (day, kind), part in months.groupby(["month_end", "credit_group"]):
        if day in done and part.loan_balance.sum():
            out.append(Figure("Overview", "60+ days late", f"{kind}, {day:%Y-%m}", float(part.late_60_balance.sum() / part.loan_balance.sum()), ""))

    def by_age(part: pd.DataFrame, column: str) -> pd.Series:
        here = deals.loc[part.deal.unique()]
        still = here.months_since_cutoff[here.status == "Still reporting"]
        total = part.groupby("months_since_cutoff")[column].sum().sort_index().cumsum() / here.pool.sum()
        return total[total.index <= still.min()] if len(still) else total

    for year, part in months[months.credit_group == "Subprime"].groupby("year_sold"):
        out += [Figure("Overview", "Net loss by age", f"Subprime, sold {year}, month {age}", float(v), "") for age, v in by_age(part, "net_loss").items()]
    one = months[months.deal == FIRST_DEAL]
    name = deals.deal_name[FIRST_DEAL]
    for measure, values in (("Net loss by age", by_age(one, "net_loss")), ("Published loss by age", by_age(one, "planned_net_loss")), ("Net loss in month", one.set_index("months_since_cutoff").net_loss),
                            ("60+ days late by age", (one.late_60_balance / one.loan_balance).set_axis(one.months_since_cutoff))):
        out += [Figure("One deal", measure, f"{name}, month {age}", float(v), "") for age, v in values.items() if v == v]
    return out


SAY = {"rate": lambda v: fmt_pct(v), "net_loss_share": lambda v: fmt_pct(v), "against_published": lambda v: fmt_pct(v), "recovery_rate": lambda v: fmt_pct(v), "published_by_now": lambda v: fmt_pct(v), "over_treasury": lambda v: f"{v:+.1f} points", "published_deals": fmt_int,
       "late_60": lambda v: fmt_pct(v, 2), "late_60_year_earlier": lambda v: fmt_pct(v, 2), "late_60_change": lambda v: f"{v:+.2f}", "net_loss_12_months": fmt_big, "net_loss_12_months_before": fmt_big, "net_loss_change": lambda v: f"{v:+.1%}"}
# Cash is kept in whole dollars, and the few loans in a rate and score group too small to show are left out of
# the rows by band. So a return may differ from the study's in the fifth decimal, and never in the digit shown.
CLOSE = 5e-5
CHECKED = OUT.parent / "measures_checked.csv"      # the same figures as Power BI's own engine works them out


def agree(a: float, b: float) -> bool:
    """The same number, apart from rounding that nobody can see in the report."""
    if max(abs(a), abs(b)) >= 1:
        return abs(a - b) <= 1e-6 * max(abs(a), abs(b))
    return abs(a - b) <= CLOSE and f"{a:.3f}" == f"{b:.3f}"


def prove(res: Results, some: list[Figure]) -> dict:
    """Compare each figure with the study's number, and register the ones only the report has."""
    res.drop_prefix("powerbi.")
    wrong, compared, added = [], 0, 0
    for f in some:
        if f.ours:
            if f.value is not None:
                res.add(f.key, f.value, SAY[f.key.split(".")[-1]](f.value), "powerbi.figures", f"{f.page} page of the Power BI report: {f.measure}")
                added += 1
            continue
        have = res.entries.get(f.key)
        if have is None or f.value is None:
            if (have is None) != (f.value is None):
                wrong.append(f"{f.page}, {f.measure}, {f.about}: the report has {f.value} and the study has {have and have['text']}")
            continue
        compared += 1
        theirs = float(have["value"])
        if not agree(f.value, theirs):
            wrong.append(f"{f.page}, {f.measure}, {f.about}: {f.value!r} in the report and {theirs!r} in the study")
    return {"figures": len(some), "compared": compared, "added": added, "wrong": wrong}


def run(res: Results | None = None) -> None:
    rows, small = copy_tables(), smallest_groups()
    if min(small.values()) < config.MIN_GROUP:
        raise SystemExit(f"a group with fewer than {config.MIN_GROUP} loans would be shown: {small}")
    size = sum((OUT / f"{t}.parquet").stat().st_size for t in TABLES) / 1e6
    jobs.say(f"power bi: {len(rows)} tables, {sum(rows.values()):,} rows, {size:.1f} MB in powerbi/data")
    res = res or Results.load()
    done = prove(res, figures())
    if done["wrong"]:
        raise SystemExit("\n".join([f"power bi: {len(done['wrong'])} figures do not match the study", *done["wrong"][:40]]))
    res.save()
    jobs.say(f"power bi: {done['compared']:,} figures match the study, and {done['added']:,} that only the report has are registered")
