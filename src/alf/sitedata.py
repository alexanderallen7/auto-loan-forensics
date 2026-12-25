"""The files the site's charts are drawn from: added-up numbers only, never a loan.

Everything goes into site/data as JSON. No group smaller than 30 loans is written, and a return is left
blank for a group under 300, where one or two big losses would swing it. What a page says in words comes
from the registry, and `disagreements` checks that the charts and the registry say the same thing.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import build, config, cubes, foresight, overview, pricing
from .groups import RATE_NAMES, SCORE_NAMES
from .ingest import deal_months as D
from .ingest import forecasts as F
from .ingest import rules as R
from .results import Results, slug

OUT = config.SITE_SRC / "data"
SHOWN_FROM = 300                                 # loans a group needs before its return is drawn
ALL = "all"
SCORES = [*SCORE_NAMES, "no score"]
WORST_FIRST = ("charged_off", "late_60", "late_30", "paying", "gone")          # where a loan can stand
DEAL_COLUMNS = ("deal", "name", "lender", "sold", "credit_group", "loans", "pool", "score", "rate", "published_life", "net_loss_share", "age", "pool_left", "late_60", "ended", "reconciles")


def tidy(x, digits: int = config.PLACES):
    """Plain JSON values, rounded, with nothing that is not a number."""
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (np.integer, int)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        x = float(x)
        return None if not math.isfinite(x) else round(x) if abs(x) >= 1e5 else round(x, digits)
    if isinstance(x, (dt.date, pd.Timestamp)):
        return str(x)[:10]
    if isinstance(x, np.ndarray):
        return [tidy(v, digits) for v in x.tolist()]
    if isinstance(x, dict):
        return {str(k): tidy(v, digits) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [tidy(v, digits) for v in x]
    return x


def write(name: str, what, out: Path | None = None) -> Path:
    path = Path(out or OUT) / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    config.save_text(path, json.dumps(tidy(what), separators=(",", ":"), ensure_ascii=False) + "\n")
    return path


def report_link(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"


# --------------------------------------------------------------------------------------- one deal
def folded(counts: pd.DataFrame) -> pd.DataFrame:
    """Loans by where they stand, with nothing under 30 shown: a status that small is counted with the next better one."""
    out = counts.copy()
    for worse, better in (*zip(WORST_FIRST, WORST_FIRST[1:]), ("gone", "paying")):           # early on hardly any loan is gone
        few = out[worse].where((out[worse] > 0) & (out[worse] < config.MIN_GROUP), 0)
        out[worse], out[better] = out[worse] - few, out[better] + few
    return out


def hundred(deal: str) -> pd.DataFrame:
    """Where every loan of the deal stood at each month end, as shares of the loans at the start: paying,
    30 to 59 days late, 60 or more days late, charged off, and paid off or otherwise gone."""
    late = pq.read_table(cubes.OUT / "late" / f"{deal}.parquet", columns=["month", "bucket", "loans"]).to_pandas()
    late = late[late.bucket >= 0].groupby(["month", "bucket"]).loans.sum().unstack(fill_value=0).reindex(columns=range(5), fill_value=0)
    cash = pq.read_table(cubes.OUT / "cash_rate_score" / f"{deal}.parquet", columns=["month", "charged_off_loans"]).to_pandas()
    off = cash.groupby("month").charged_off_loans.sum().reindex(late.index).fillna(0).cumsum()
    start = late.loc[0].sum()
    out = pd.DataFrame({"paying": late[0] + late[1], "late_30": late[2], "late_60": late[3] + late[4], "charged_off": off})
    # A loan can be written off and still have a balance for a month, so the open ones are counted first.
    out["gone"] = (start - out.sum(axis=1)).clip(lower=0)
    out = folded(out)
    return out / out.sum(axis=1).to_numpy()[:, None]


def deal_bands(one: pd.DataFrame) -> dict | None:
    """One deal's unsubsidized loans by interest rate, in the picker's layout. `one` is its line in the deals table."""
    cube = pricing.load_cube("cash_rate_score", list(one.deal))
    cash = pricing.follow(one, cube, pricing.positions(cube, "rate_band", RATE_NAMES), RATE_NAMES)
    return _cell(cash, np.ones(1, bool), np.arange(len(RATE_NAMES)))


def one_deal(row: dict, book: dict[str, foresight.Deal], model: np.ndarray | None, told: dict, ahead: dict | None, bands: dict | None) -> dict:
    """Everything the deal page shows. `row` is the deal's line in `overview.each_deal`."""
    deal = row["deal"]
    t = pq.read_table(D.DEAL_MONTHS / f"{deal}.parquet").to_pandas().sort_values("period")
    first_age = book[deal].age[0] - (t[t.cum_net_loss.notna()].period.iloc[0] - t.period.iloc[0]) if deal in book else 1
    age = (t.period - t.period.iloc[0] + first_age).astype(int)
    late, stand = overview.late_share(deal), hundred(deal)
    # The loan files count months from the first one, and month zero is the cutoff.
    number = dict(pq.read_table(R.POOL / f"{deal}.parquet", columns=["period", "month"]).to_pandas().itertuples(index=False))
    at = lambda frame, column: [frame[column].get(number.get(p, -1)) for p in t.period]
    enough = [n is not None and n >= config.MIN_GROUP for n in at(late, "loans")]
    last = int(age.iloc[-1])
    out = {k: v for k, v in row.items()}
    out |= {"months": {"age": age.tolist(), "month": t.period.tolist(), "net": (t.cum_net_loss / row["pool"]).tolist(), "left": (t.pool_end / row["pool"]).tolist(), "charged_off": t.charged_off.tolist(),
                       "recovered": t.recovered.tolist(), "late_60": [v if e and v == v else None for v, e in zip(at(late, "late_60"), enough)], "filed": [str(d) for d in t.filed],
                       "accession": t.accession.tolist()},
            "hundred": {c: [None if v is None else round(float(v), 4) for v in [stand[c].iloc[0], *at(stand, c)]] for c in stand},      # the cutoff, then each month above
            "published": None, "bands": bands, "ahead": ahead}
    if row["published_life"] is not None:
        out["published"] = {"life": row["published_life"], "to_call": row["published_to_call"], "timing": told.get("timing"), "sentence": told.get("sentence"), "link": told.get("link")}
    if deal in book:
        got = foresight.curves(book, book[deal], model)
        upto = reach(last, row["ended"]) + 1
        out["curves"] = {k: None if v is None else [round(float(x), config.PLACES) for x in v[:upto]] for k, v in got.items()}
    return out


def reach(last: int, ended: bool) -> int:
    """How many months of forecast curves a deal's page gets. An open deal's run on, because the weekly job adds months."""
    return min(foresight.LONGEST, max(last if ended else last + 24, 48))


# ------------------------------------------------------------------------- the picker: did the rate cover it?
def picker(deals: pd.DataFrame) -> dict[str, dict]:
    """For each lender (and all of them), each year of sale and each score band: what each rate band was
    charged, lost and returned. Unsubsidized loans, deals old enough to judge."""
    sample = pricing.eligible(deals)
    names, B, S = list(sample.deal), len(RATE_NAMES), len(SCORES)
    cube = pricing.load_cube("cash_rate_score", names)
    rate, score = pricing.positions(cube, "rate_band", RATE_NAMES), pricing.positions(cube, "score_band", SCORES)
    cash = pricing.follow(sample, cube, np.where((rate >= 0) & (score >= 0), score * B + rate, -1), list(range(S * B)))
    years = sorted(int(y) for y in sample.sale_year.unique())
    out = {}
    for lender in [ALL, *sorted(sample.lender.unique())]:
        cells = {}
        for year in [ALL, *years]:
            some = np.ones(len(sample), bool) if lender == ALL else (sample.lender == lender).to_numpy()
            some = some & (np.ones(len(sample), bool) if year == ALL else (sample.sale_year == year).to_numpy())
            if not some.any():
                continue
            for s in [ALL, *range(S)]:
                into = np.concatenate([np.arange(B) if s in (ALL, k) else np.full(B, -1) for k in range(S)])
                cell = _cell(cash, some, into)
                if cell:
                    cells[f"{year}|{s}"] = cell
        out[lender] = {"years": [y for y in years if f"{y}|{ALL}" in cells], "cells": cells}
    return out


def _cell(cash: pricing.Cash, deals: np.ndarray, into: np.ndarray) -> dict | None:
    """One choice in the picker: a value for each rate band, and one for all rates together (last)."""
    B = len(RATE_NAMES)
    bands, whole = pricing.collapse(cash, deals, into, B), pricing.collapse(cash, deals, np.where(into >= 0, 0, -1), 1)
    t = pd.concat([pricing.table(bands, RATE_NAMES), pricing.table(whole, [ALL])], ignore_index=True)
    if t.loans.iloc[-1] < SHOWN_FROM:
        return None
    held = (cash.out[deals][:, into >= 0].sum(1) > 0).sum()
    show = t.loans >= SHOWN_FROM
    number = lambda column: [v if s else None for v, s in zip(t[column], show)]
    return {"deals": int(held), "loans": [int(n) if n >= config.MIN_GROUP else None for n in t.loans], "balance": [v if n >= config.MIN_GROUP else None for v, n in zip(t.balance, t.loans)],
            "charged": number("charged"), "return": number("return"), "after_fee": number("after_fee"), "loss": number("loss_share"), "treasury": number("treasury")}


# --------------------------------------------------------------------------------------- whole pages
def rates(out: dict) -> dict:
    """The study's main tables for question 1, with only the columns the page draws."""
    keep = ("group", "deals", "loans", "balance", "charged", "return", "return_low", "return_high", "after_fee", "treasury", "loss_share", "interest_share", "charged_off_share")
    cuts = {name: [{k: r.get(k) for k in keep} for r in rows if r["loans"] >= config.MIN_GROUP] for name, rows in out["cuts"].items()}
    grid = lambda g: {"rows": g["rows"], "columns": g["columns"], "loans": [[n if n >= config.MIN_GROUP else None for n in row] for row in g["loans"]], "return": g["return"], "loss": g["loss"], "treasury": g["treasury"]}
    return {"all": {k: out["all"].get(k) for k in keep if k != "group"}, "cuts": cuts, "score_by_rate": grid(out["score_by_rate"]), "lender_by_rate": grid(out["lender_by_rate"]),
            "without_top_lender": out["without_top_lender"], "flat": out["flat"], "by_year": out["by_year"], "moved": out["moved"], "same_lenders": out.get("same_lenders", []), "rate_bands": out["rate_bands"], "rate_edges": out["rate_edges"]}


def lender_page(row: dict, deals: list[dict], book: dict[str, foresight.Deal], choice: dict | None) -> dict:
    """One lender: its deals, each deal's losses by month, and what its rates brought in."""
    lines = []
    for r in deals:
        d = book.get(r["deal"])
        if d is not None:
            lines.append({"deal": r["deal"], "name": r["name"], "year": r["sold"].year, "ended": r["ended"], "age": d.age.tolist(), "net": [round(float(v), config.PLACES) for v in d.net], "published": r["published_life"]})
    cell = (choice or {}).get("cells", {}).get(f"{ALL}|{ALL}")
    return row | {"rows": [[r[c] for c in DEAL_COLUMNS] for r in deals], "columns": DEAL_COLUMNS, "lines": lines, "rates": cell, "bands": RATE_NAMES}


def run(res: Results, deals: pd.DataFrame, facts: dict, forecasts: pd.DataFrame | None = None, at_sale: pd.DataFrame | None = None, say=print) -> None:
    """Write every file. `facts` comes from overview.run, `forecasts` from ahead.forecast and `at_sale` from foresight.run."""
    book, told = foresight.load(deals), {r["deal"]: r for r in pq.read_table(F.OUT).to_pylist()}
    models = foresight.model_curves(book)
    open_now = {} if forecasts is None else {r["deal"]: r for r in forecasts.to_dict("records")}
    choices = picker(deals)
    for lender, what in choices.items():
        write(f"picker/{lender}", what)
    write("home", {"cell": choices[ALL]["cells"][f"{ALL}|{ALL}"], "bands": RATE_NAMES})
    write("picker", {"lenders": [{"slug": ALL, "name": "All lenders"}, *({"slug": r["lender"], "name": r["name"]} for r in sorted(facts["lenders"], key=lambda r: r["name"]) if r["lender"] in choices)],
                     "scores": SCORES, "bands": RATE_NAMES, "edges": config.RATE_EDGES, "least": SHOWN_FROM})
    say(f"site data: picker for {len(choices) - 1} lenders")
    write("rates", rates(build.read("pricing")))
    judged = set(pricing.eligible(deals).deal)
    by_name = deals.set_index("deal")
    for row in facts["deals"]:
        bands = deal_bands(by_name.loc[[row["deal"]]].reset_index()) if row["deal"] in judged else None
        write(f"deals/{row['deal']}", one_deal(row, book, models.get(row["deal"]), told.get(row["deal"], {}), open_now.get(row["deal"]), bands))
    write("deals", {"columns": DEAL_COLUMNS, "rows": [[r[c] for c in DEAL_COLUMNS] for r in facts["deals"]], "lenders": {r["lender"]: r["name"] for r in facts["lenders"]}})
    say(f"site data: {len(facts['deals'])} deals")
    write("lenders", facts["lenders"])
    for row in facts["lenders"]:
        write(f"lenders/{row['lender']}", lender_page(row, [d for d in facts["deals"] if d["lender"] == row["lender"]], book, choices.get(row["lender"])))
    for name in ("model", "foresight", "ahead"):
        if (build.DATA / f"{name}.json").exists():
            write(name, build.read(name))
    if forecasts is not None:
        write("open", open_page(forecasts, facts["deals"]))
    tables(facts, choices, forecasts, at_sale)


# ------------------------------------------------------------------------------------------ to take away
CSVS = {"lenders.csv": "lender", "deals.csv": "deal", "deal_months.csv": "deal and month", "returns_by_rate.csv": "lender, year of sale, score band and rate band",
        "forecasts_at_sale.csv": "deal and age", "open_deals.csv": "deal still running"}


def save_csv(name: str, rows: list[dict], out: Path | None = None) -> None:
    folder = Path(out or OUT) / "csv"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
        w.writeheader(), w.writerows([{k: "" if (v := tidy(x)) is None else v for k, x in r.items()} for r in rows])


def tables(facts: dict, choices: dict, forecasts: pd.DataFrame | None, at_sale: pd.DataFrame | None, out: Path | None = None) -> None:
    """The numbers behind the charts as CSV files."""
    save = lambda name, rows: save_csv(name, rows, out)
    save("lenders.csv", [{"lender": r["name"], "deals": r["deals"], "still_open": r["open"], "loans": r["loans"], "balance_usd": r["pool"], "average_score": r["score"], "average_rate": r["rate"],
                          "servicing_fee": r["fee"], "deals_old_enough_to_judge": r["judged"], "net_loss_share_of_those": r["net_loss_share"]} for r in facts["lenders"]])
    save("deals.csv", [{"deal": r["deal"], "name": r["name"], "lender": r["lender"], "sold": r["sold"], "cutoff": r["cutoff"], "credit_group": r["credit_group"], "loans": r["loans"], "balance_usd": r["pool"],
                        "average_score": r["score"], "no_score_share": r["no_score_share"], "average_rate": r["rate"], "average_term_months": r["term"], "average_loan_to_value": r["ltv"], "used_share": r["used_share"],
                        "subsidized_share": r["subsidized_share"], "servicing_fee": r["servicing_fee"], "published_loss_assumption": r["published_life"], "months": r["age"], "ended": r["ended"],
                        "net_loss_share": r["net_loss_share"], "balance_left_share": r["pool_left"], "late_60_share": r["late_60"], "matches_its_reports": r["reconciles"], "sec_cik": r["cik"], "prospectus": r["prospectus"]}
                       for r in facts["deals"]])
    save("deal_months.csv", month_rows([r["deal"] for r in facts["deals"]]))
    save("returns_by_rate.csv", [{"lender": lender, "year_sold": key.split("|")[0], "score_band": s if (s := key.split("|")[1]) == ALL else SCORES[int(s)], "rate_band": [*RATE_NAMES, ALL][i],
                                  "deals_in_the_choice": cell["deals"], "loans": n, "balance_usd": cell["balance"][i], "average_rate": cell["charged"][i], "net_loss_share": cell["loss"][i],
                                  "return_after_losses": cell["return"][i], "return_after_losses_and_fee": cell["after_fee"][i], "treasury_2_year": cell["treasury"][i]}
                                 for lender, what in choices.items() for key, cell in what["cells"].items() for i, n in enumerate(cell["loans"]) if n])
    if at_sale is not None:
        save("forecasts_at_sale.csv", [{"deal": r.deal, "sold": r.sold, "age_months": r.age, "at": "end of the deal" if r.target == "end" else f"month {r.target}", "net_loss_share": r.actual, "published": r.a, "published_corrected": r.b,
                                        "lenders_recent_deals": r.c, "loan_model": r.d, "scored": bool(r.scored)} for r in at_sale.itertuples()])
    if forecasts is not None:
        save("open_deals.csv", open_table(forecasts, facts["deals"]))


def month_rows(names) -> list[dict]:
    """Every monthly report of some deals. The weekly job adds to this file and reads the deals' histories from it."""
    out = []
    for deal in names:
        t = pq.read_table(D.DEAL_MONTHS / f"{deal}.parquet", columns=["period", "filed", "accession", "pool_end", "charged_off", "recovered", "cum_net_loss"]).to_pandas().sort_values("period")
        out += [{"deal": deal, "month": f"{m.period // 12}-{m.period % 12 + 1:02d}", "filed": m.filed, "balance_left_usd": m.pool_end, "charged_off_usd": m.charged_off, "recovered_usd": m.recovered,
                 "net_loss_to_date_usd": m.cum_net_loss, "sec_accession": m.accession} for m in t.itertuples()]
    return out


def open_table(forecasts: pd.DataFrame, deals: list[dict]) -> list[dict]:
    """The same forecasts as rows of a file, each with the day it was made."""
    keep = {"deal": "deal", "made": "made", "age": "months_since_cutoff", "net": "net_loss_share", "in_12": "in_12_months", "end": "at_the_end", "low": "at_the_end_low", "high": "at_the_end_high", "benchmark": "development_factor_at_the_end"}
    return [{new: r[old] for old, new in keep.items()} for r in open_page(forecasts, deals)["rows"]]


def open_page(forecasts: pd.DataFrame, deals: list[dict]) -> dict:
    """The current forecast of every deal still running, each with the day it was made."""
    known = {r["deal"]: r for r in deals}
    rows = []
    for r in forecasts.sort_values("deal").to_dict("records"):
        d = known[r["deal"]]
        rows.append({"made": str(r["made"])[:10], "deal": r["deal"], "name": d["name"], "lender": d["lender"], "group": d["credit_group"], "sold": d["sold"], "age": r["age"], "left": d["pool_left"], "net": r["net"], "published": d["published_life"],
                     "end": r["at_60"], "low": r["low_60"], "high": r["high_60"], "in_12": r["at_12"], "low_12": r["low_12"], "high_12": r["high_12"], "benchmark": r["benchmark_60"]})
    return {"made": max(r["made"] for r in rows) if rows else None, "rows": rows}


# --------------------------------------------------------------------------------------- the check
def disagreements(res: Results, folder: Path | None = None) -> list[str]:
    """Numbers in the chart files that differ from the registry's newest number for the same thing."""
    folder, bad = Path(folder or OUT), []
    read = lambda name: json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))

    def same(key: str, value) -> None:
        if value is None:
            return
        key = res.newest(key)
        if key not in res.entries:
            bad.append(f"{key} is drawn but not in RESULTS")
        elif abs(float(res.value(key)) - float(value)) > max(6e-6, abs(float(value)) * 1e-5):
            bad.append(f"{key}: the chart has {value}, RESULTS has {res.value(key)}")

    table = read("deals")
    for row in table["rows"]:
        r = dict(zip(table["columns"], row))
        for column in ("loans", "pool", "score", "rate", "published_life", "net_loss_share", "pool_left", "late_60"):
            same(f"deal.{r['deal']}.{column}", r[column])
        same(f"deal.{r['deal']}.months", r["age"])
        one = read(f"deals/{r['deal']}")
        last = next((v for v in reversed(one["months"]["net"]) if v is not None), None)
        same(f"deal.{r['deal']}.net_loss_share", last)
    for r in read("lenders"):
        for column in ("deals", "open", "loans", "pool", "score", "rate", "net_loss_share"):
            same(f"lender.{r['lender']}.{column}", r[column])
    got = read("rates")
    for cut, rows in got["cuts"].items():
        for r in rows:
            for column in ("loans", "balance", "charged", "return", "return_low", "return_high", "after_fee", "treasury", "loss_share"):
                same(f"pricing.{cut}.{slug(r['group'])}.{column}", r.get(column))
    whole = read(f"picker/{ALL}")["cells"][f"{ALL}|{ALL}"]
    for i, band in enumerate(RATE_NAMES):
        for column, name in (("loans", "loans"), ("return", "return"), ("loss", "loss_share"), ("charged", "charged")):
            if whole["loans"][i]:
                same(f"pricing.rate.{slug(band)}.{name}", whole[column][i])
    same("pricing.all.return", whole["return"][-1]), same("pricing.all.loans", whole["loans"][-1])
    return bad


def small_groups(folder: Path | None = None) -> list[str]:
    """Any count of loans between 1 and 29 in the files, written out or as a share of a deal's loans, which
    would break the 30-loan rule. The shares are rounded to four decimals, so they are given that much room."""
    bad = []

    def shares(deal: dict, where: str) -> None:
        for status, values in deal["hundred"].items():
            counts = np.array([v for v in values if v is not None]) * deal["loans"]
            if ((counts > 0) & (counts < config.MIN_GROUP - deal["loans"] * 5e-5)).any():
                bad.append(f"{where}.hundred.{status}")

    def look(x, where: str) -> None:
        if isinstance(x, dict):
            if "hundred" in x:
                shares(x, where)
            for k, v in x.items():
                if k == "loans":
                    values = np.array([n for n in _flat(v) if isinstance(n, (int, float))])
                    if ((values > 0) & (values < config.MIN_GROUP)).any():
                        bad.append(f"{where}.{k}")
                look(v, f"{where}.{k}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                if isinstance(v, (dict, list)):
                    look(v, f"{where}[{i}]")

    for path in sorted(Path(folder or OUT).rglob("*.json")):
        look(json.loads(path.read_text(encoding="utf-8")), path.name)
    return bad


def _flat(x):
    if isinstance(x, list):
        for v in x:
            yield from _flat(v)
    else:
        yield x
