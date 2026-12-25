"""How much data there is, and the plain facts of every lender and deal.

These go into the registry one by one, so a page, the Excel file and the Power BI report can all cite
"Exeter 2022-1 has lost 24.56%" from the same place.
"""
from __future__ import annotations

import datetime as dt
import re

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes, groups
from .ingest import deal_months as D
from .ingest import index as ix
from .ingest import loans as L
from .ingest import rules as R
from .results import Results, fmt_big, fmt_int, fmt_num, fmt_pct, slug
from .risk import frame

LATE_60 = 3                                      # the first bucket of cubes.LATE that is 60 days late or more
WEIGHTED = {"score": (lambda v: fmt_int(v), "average credit score, weighted by balance"), "rate": (fmt_pct, "average interest rate"),
            "ltv": (lambda v: fmt_pct(v, 0), "average loan-to-value"), "term": (lambda v: fmt_int(v), "average length of the loans, months"),
            "used_share": (lambda v: fmt_pct(v, 0), "share of the balance on used cars"), "subsidized_share": (lambda v: fmt_pct(v, 0), "share of the balance with a subsidized rate"),
            "no_score_share": (fmt_pct, "share of the balance with no credit score")}


def deal_name(deal: str, lender: str, lender_name: str) -> str:
    """"exeter-select-2025-1" is shown as "Exeter Select 2025-1"."""
    return f"{lender_name} {deal[len(lender) + 1:].upper()}"


def trust_name(filed: str) -> str:
    """The trust's name as most of its filings have it. A few were typed in capitals, one with a stray space."""
    words, number = re.fullmatch(r"(.*?)\s*(\d{4}-\s*\w+)?", filed).groups()
    return f"{words.title() if words.isupper() and len(words) > 12 else words} {(number or '').replace(' ', '')}".strip()


def stepped_in(paid_in: pd.DataFrame) -> dict[str, dict]:
    """What a lender or its affiliate put into each deal after the sale: cash, the years it came in, and servicing fees given up.
    `paid_in` is read from the monthly reports (ingest/bonds.py)."""
    out = {}
    for deal, part in paid_in[paid_in.source == "lender"].groupby("deal", sort=False):
        cash = part[part.what == "cash"]
        out[deal] = {"cash": float(cash.amount.sum()), "years": sorted({int(str(day)[:4]) for day in cash.paid_on}), "fees": float(part[part.what == "fee"].amount.sum())}
    return out


def set_aside(deal: str) -> dict:
    """What a deal's loan files hold that its losses don't show: dollars paid for loans bought back while 60 or more days late, how
    many loans that was, and principal booked in the month a loan was charged off, which is mostly the sale of the car."""
    t = pq.read_table(cubes.OUT / "cash_rate_score" / f"{deal}.parquet", columns=["month", "bought_late", "bought_late_loans", "sold_first"]).to_pandas()
    t = t[t.month > 0]
    loans, paid = int(t.bought_late_loans.sum()), float(t.bought_late.sum()) / 100
    enough = loans >= config.MIN_GROUP                                     # fewer are left blank, and so is what they cost
    return {"late": paid if enough or not loans else None, "late_loans": loans if enough else None, "sold_first": float(t.sold_first.sum()) / 100}


def came_back(charged_off: float, recovered: float, sold_first: float) -> float | None:
    """The share of a charged-off balance that came back. Some lenders book the sale of the car as principal and write off only the
    rest, so that principal goes back on both sides. None where the reports print no charge-offs, only what is left of them."""
    return float((recovered + sold_first) / (charged_off + sold_first)) if charged_off > 0 else None


def in_words(day: dt.date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def month_in_words(period: int) -> str:
    return f"{dt.date(period // 12, period % 12 + 1, 1):%B %Y}"


def late_share(deal: str) -> pd.DataFrame:
    """The balance 60 or more days late at each month end, as a share of the balance still open. A month in which no loan
    is even a day late, between two months in which some are, is a file that left the column empty: that share is unknown."""
    t = pq.read_table(cubes.OUT / "late" / f"{deal}.parquet", columns=["month", "bucket", "loans", "balance"]).to_pandas()
    t = t[t.bucket >= 0]
    whole = t.groupby("month")[["loans", "balance"]].sum()
    behind = t[t.bucket >= LATE_60].groupby("month").balance.sum()
    whole["late_60"] = behind.reindex(whole.index).fillna(0) / whole.balance
    some = t[t.bucket >= 1].groupby("month").loans.sum().reindex(whole.index).fillna(0) > 0
    whole.loc[~some & some.shift(1, fill_value=False) & some.shift(-1, fill_value=False), "late_60"] = np.nan
    return whole


RULES = {"judge_months": (config.JUDGE_MONTHS, "months of reports a deal needs before its returns are judged, unless it has ended"), "min_group": (config.MIN_GROUP, "smallest group of loans shown anywhere"),
         "band_loans": (config.MIN_BAND_LOANS, "loans a rate band needs to count in the study's results"), "shown_from": (300, "loans a group needs before its return is drawn on the site"),
         "draws": (config.RETURN_DRAWS, "redraws behind an interval"), "subprime_below": (config.SUBPRIME_BELOW, "average credit score below which a pool is called subprime"), "prime_from": (config.PRIME_FROM, "average credit score from which a pool is called prime"), "good_score": (config.GOOD_SCORE, "credit score from which a loan counts as a good score when scores are compared at the same rate"), "forecast_draws": (config.FORECAST_DRAWS, "redraws behind an interval on forecast errors"),
         "recent_deals": (config.RECENT_DEALS, "the lender's earlier deals behind forecasts (b) and (c)"), "record_months": (config.MIN_RATIO_MONTHS, "months of public results an earlier deal needs")}


def rules(res: Results) -> None:
    """The thresholds fixed in docs/plan.md, so a page can cite them like any other number."""
    for key, (value, note) in RULES.items():
        res.add(f"rule.{key}", value, fmt_int(value), "docs/plan.md", note)
    res.add("rule.too_good_auc", config.TOO_GOOD_AUC, fmt_num(config.TOO_GOOD_AUC, 2), "docs/plan.md", "an AUC inside a deal above this is treated as a bug until it has been traced")
    for key, year in zip(("compared_first", "compared_last"), config.COMPARED_YEARS):
        res.add(f"rule.{key}", year, str(year), "docs/plan.md", "year of sale compared")


def not_deals(res: Results) -> None:
    """Companies that filed loan data and are not car loan deals, by why they are left out."""
    _, deals, left, _ = ix.sort_out(ix.stored())
    slugs = {"leases": "leases", "motorcycles": "motorcycles", "companies that set up trusts": "set_up", "other assets, mostly commercial mortgages": "other_assets"}
    for reason, n in left.items():
        res.add(f"data.left.{slugs.get(reason, 'other')}", n, fmt_int(n), "overview.not_deals", f"companies left out: {reason}")


def changes(res: Results, plan: str | None = None) -> None:
    """How many times the plan was changed, and how many of those came after some result had been seen."""
    text = (config.ROOT / "docs" / "plan.md").read_text(encoding="utf-8") if plan is None else plan
    rows = [line.split("|") for line in text[text.index("## Amendment log"):].splitlines() if re.match(r"\| \d+ \|", line)]
    after = [r for r in rows if not r[4].strip().lower().startswith("before")]
    res.add("plan.changes", len(rows), fmt_int(len(rows)), "docs/plan.md", "changes to the plan")
    full = [r for r in after if r[4].strip().lower().startswith("after the full result")]
    res.add("plan.changes_after", len(after), fmt_int(len(after)), "docs/plan.md", "changes made after a trial run or a result")
    res.add("plan.changes_trial", len(after) - len(full), fmt_int(len(after) - len(full)), "docs/plan.md", "changes made after a trial run on part of the data, before the full result")
    res.add("plan.changes_full", len(full), fmt_int(len(full)), "docs/plan.md", "changes made after the full result")


def judged(deals: pd.DataFrame) -> pd.Series:
    return deals.reconciles & ((deals.age >= config.JUDGE_MONTHS) | deals.ended)


def weigh(part: pd.DataFrame, column: str) -> float | None:
    """An average over deals, weighted by balance at cutoff, over the deals that have it."""
    got = part[part[column].notna()]
    return float(np.average(got[column], weights=got.opening_balance)) if len(got) else None


def sizes(res: Results, deals: pd.DataFrame, found: int, lenders: int) -> dict:
    add = lambda key, value, text, note: res.add(f"data.{key}", value, text, "overview.sizes", note)
    rows = sum(pq.read_metadata(R.MONTHS / f"{d}.parquet").num_rows for d in deals.deal)
    files = pd.concat([pq.read_table(L.FILES / f"{d}.parquet", columns=["deal", "filed", "how", "fetched_bytes", "xml_bytes"]).to_pandas() for d in deals.deal], ignore_index=True)
    reports = sum(pq.read_metadata(D.DEAL_MONTHS / f"{d}.parquet").num_rows for d in deals.deal)
    good = deals[deals.reconciles]
    out = {"deals_found": found, "deals_too_new": found - len(deals), "deals": len(deals), "deals_reconciled": len(good), "deals_left_out": len(deals) - len(good), "deals_judged": int(judged(deals).sum()), "deals_open": int((~deals.ended).sum()),
           "lenders": lenders, "loans": int(deals.loans.sum()), "loan_months": rows, "loan_files": len(files), "reports": reports,
           "charged_off": int(deals.loans_charged_off.sum())}
    notes = {"deals_found": "car loan deals in the SEC's index", "deals_too_new": "deals that have not filed a month yet", "deals": "deals loaded", "deals_reconciled": "deals whose loan files match their own reports", "deals_left_out": "deals left out because they do not",
             "deals_judged": "deals old enough to judge", "deals_open": "deals still reporting", "lenders": "lender programs", "loans": "loans", "loan_months": "loan-month records",
             "loan_files": "monthly loan files read", "reports": "monthly deal reports read", "charged_off": "loans charged off"}
    for key, value in out.items():
        add(key, value, fmt_int(value), notes[key])
    big = lambda n, digits=1: f"{n / 1e9:,.{digits}f} billion" if n >= 1e9 else f"{n / 1e6:,.{digits}f} million"
    for key in ("loans", "loan_months"):
        add(f"{key}_words", out[key], big(out[key]), notes[key])
    out["pool"] = float(deals.pool.sum())
    add("pool", out["pool"], fmt_big(out["pool"]), "balance of every loan at its deal's cutoff")
    out["downloaded"] = packed(files)
    add("downloaded", out["downloaded"], f"{fmt_int(out['downloaded'] / 1e9)} GB", "packed loan files downloaded from the SEC")
    add("unpacked", int(files.xml_bytes.sum()), f"{fmt_num(files.xml_bytes.sum() / 1e12)} TB", "the same files unpacked")
    out["net_loss"] = float(deals.net_loss.sum())
    add("net_loss", out["net_loss"], fmt_big(out["net_loss"]), "net loss so far on every deal, from the deals' own reports")
    first, last, newest = min(deals.sold), max(deals.sold), max(files.filed)
    for key, day, note in (("first_sale", first, "first deal in the data was sold"), ("last_sale", last, "last deal in the data was sold"), ("last_filing", newest, "newest filing in the data")):
        out[key] = str(day)
        add(key, str(day), in_words(day), note)
    return out


def again(ids: list[np.ndarray], parts: int = 16) -> int:
    """How many loans had been in an earlier deal. `ids` holds each deal's loans, in order of sale."""
    found = 0
    for p in range(parts):                                         # a sixteenth at a time, to stay small in memory
        mine = [x[x % parts == p] for x in ids]
        found += int(frame.seen_before(np.concatenate(mine), np.repeat(np.arange(len(mine)), [len(x) for x in mine])).sum())
    return found


def before_the_deal(res: Results, deals: pd.DataFrame) -> None:
    """How many loans had been in an earlier deal, and how old the ones the returns are taken from were when their deal began."""
    con = duckdb.connect(config={"threads": 2, "memory_limit": "700MB"})
    every, some, ages = [], [], []
    for r, old_enough in zip((t := deals.sort_values(["sold", "deal"])).itertuples(), judged(t)):
        path = str(R.LOANS / f"{r.deal}.parquet").replace("\\", "/")
        got = con.execute(f"""select {frame.SAME_LOAN} id, {groups.SQL['subsidized']} subsidized, {groups.SQL['rate_band']} band, {r.cutoff.year * 12 + r.cutoff.month - 1} - made_month as old, opening_balance / 100.0 balance
                              from read_parquet('{path}') where opening_balance > 0""").df()
        mine = got[got.subsidized == 0] if old_enough else got[:0]
        every.append(got.id.to_numpy(np.uint64)), some.append(mine.id.to_numpy(np.uint64)), ages.append(mine[mine.old.notna()][["band", "old", "balance"]].astype("float32"))
    add = lambda key, value, text, note: res.add(f"data.{key}", value, text, "overview.before_the_deal", note)
    age = pd.concat(ages, ignore_index=True).astype({"balance": float})
    for key, ids, loans, what in (("", every, int(deals.loans.sum()), "loans"), ("judged.", some, sum(map(len, some)), "loans the returns are taken from")):
        twice = again(ids)
        add(f"{key}loans_again", twice, fmt_int(twice), f"{what} that had been in an earlier deal, found by facts that never change"), add(f"{key}loans_different", loans - twice, fmt_int(loans - twice), f"{what}, each counted once")
    average = lambda part: float(np.average(part.old, weights=part.balance))
    share = float(age.balance[age.old >= 6].sum() / age.balance.sum())
    add("judged.months_old", average(age), fmt_num(average(age), 1), "average age of those loans on their deal's cutoff date, months, weighted by balance"), add("judged.six_months_share", share, fmt_pct(share, 0), "share of their balance that was six months old or more")
    for band, part in age[age.band >= 0].groupby("band"):
        months = average(part)
        add(f"judged.months_old.{slug(groups.RATE_NAMES[int(band)])}", months, fmt_num(months, 1), "average age on the cutoff date, by interest rate")


def packed(files: pd.DataFrame) -> int:
    """Bytes downloaded as zips. A few dozen files came as plain XML instead, and what those took on the way isn't known."""
    return int(files.fetched_bytes[files.how == "zip"].sum())


def notes_read(res: Results, path=None) -> None:
    """How many deals' own notes on their loan files (Exhibit 103) were read."""
    path = path or config.LAKE / "comments.parquet"
    if path.exists():
        n = pq.read_table(path, columns=["deal"]).to_pandas().deal.nunique()
        res.add("data.notes_read", n, fmt_int(n), "overview.notes_read", "deals whose lender's notes on its loan file were read")


def lenders(res: Results, deals: pd.DataFrame, given: dict[str, dict] | None = None) -> list[dict]:
    """One row per lender, in order of dollars. `given` is what lenders put into their deals, from `stepped_in`."""
    out = []
    old = judged(deals)
    for slug, part in deals.groupby("lender"):
        add = lambda key, value, text, note: res.add(f"lender.{slug}.{key}", value, text, "overview.lenders", note)
        row = {"lender": slug, "name": part.lender_name.iloc[0], "deals": len(part), "open": int((~part.ended).sum()), "left_out": int((~part.reconciles).sum()),
               "loans": int(part.loans.sum()), "pool": float(part.pool.sum()), "first": int(part.sale_year.min()), "last": int(part.sale_year.max())}
        add("deals", row["deals"], fmt_int(row["deals"]), "deals"), add("open", row["open"], fmt_int(row["open"]), "deals still reporting")
        add("loans", row["loans"], fmt_int(row["loans"]), "loans"), add("pool", row["pool"], fmt_big(row["pool"]), "balance at cutoff")
        for column, (show, note) in WEIGHTED.items():
            row[column] = weigh(part, column)
            if row[column] is not None:
                add(column, row[column], show(row[column]), note)
        done = part[old[part.index] & part.net_loss.notna()]
        row["judged"] = len(done)
        add("judged", len(done), fmt_int(len(done)), "deals old enough to judge")
        row["net_loss_share"] = float(done.net_loss.sum() / done.pool.sum()) if len(done) else None
        if len(done):
            add("net_loss_share", row["net_loss_share"], fmt_pct(row["net_loss_share"], 2), "net loss so far on deals old enough to judge, share of their balance at cutoff")
        row["net_loss"] = float(part.net_loss.sum())
        add("net_loss", row["net_loss"], fmt_big(row["net_loss"]), "net loss so far on all of its deals, from the deals' own reports")
        row["fee"] = weigh(part.assign(servicing_fee=part.servicing_fee), "servicing_fee")
        if row["fee"]:
            add("fee", row["fee"], fmt_pct(row["fee"], 2), "yearly servicing fee")
        for key, note in (("cash", "cash its affiliate put into its deals after they were sold"), ("fees", "servicing fees it gave up")):
            some = [g[key] for d in part.deal if (g := (given or {}).get(d)) and g[key] > 0]
            if some:
                add(f"gave.{key}", sum(some), fmt_big(sum(some)), note), add(f"gave.{key}_deals", len(some), fmt_int(len(some)), f"deals: {note}")
        row["group"] = "subprime" if (row["score"] or 0) < config.SUBPRIME_BELOW else "near-prime" if row["score"] < config.PRIME_FROM else "prime"
        out.append(row)
    return sorted(out, key=lambda r: -r["pool"])


def latest(add, row: dict) -> None:
    """The numbers about a deal that move with every report. `add` takes a key, a value, its text and a note."""
    add("months", row["age"], fmt_int(row["age"]), "months from the cutoff to the last report")
    if row["net_loss"] is not None:
        add("net_loss", row["net_loss"], fmt_big(row["net_loss"]), "net loss so far, from the deal's own report")
        add("net_loss_share", row["net_loss_share"], fmt_pct(row["net_loss_share"], 2), "net loss so far, share of the balance at cutoff")
    for key, note in (("pool_left", "balance left at the last report, share of the start"), ("late_60", "balance 60 or more days late at the last report, share of the balance still open")):
        if row[key] is not None:
            add(key, float(row[key]), fmt_pct(row[key], 1), note)


def at_last_report(r: dict) -> dict:
    """The deal's age, month and late loans at its last report, which is where its losses and balance come from. Some
    lenders' loan files come out before the report, so the deal's newest file can be a month further on."""
    told = max(pq.read_table(D.DEAL_MONTHS / f"{r['deal']}.parquet", columns=["period"])["period"].to_pylist())
    seen = late_share(r["deal"]).loc[:told - int(r["first_period"]) + 1].iloc[-1]
    return {"age": told - int(r["first_period"]) + int(r["first_months"]), "last": month_in_words(told), "late_60": float(seen.late_60) if seen.loans >= config.MIN_GROUP else None}


def each_deal(res: Results, deals: pd.DataFrame, given: dict[str, dict] | None = None) -> list[dict]:
    out = []
    for r in deals.sort_values(["sold", "deal"]).to_dict("records"):
        add = lambda key, value, text, note: res.add(f"deal.{r['deal']}.{key}", value, text, "overview.each_deal", note)
        row = {k: r[k] for k in ("deal", "lender", "sold", "cutoff", "credit_group", "loans", "pool", "score", "rate", "term", "ltv", "used_share", "subsidized_share", "no_score_share", "keeps",
                                 "published_life", "published_to_call", "months", "ended", "reconciles", "net_loss", "net_loss_share", "pool_left", "servicing_fee", "cik", "trust", "prospectus")}
        row = {k: None if isinstance(v, float) and v != v else v for k, v in row.items()}
        aside, gave = set_aside(r["deal"]), (given or {}).get(r["deal"], {})
        row |= {"name": deal_name(r["deal"], r["lender"], r["lender_name"]), "trust": trust_name(r["trust"]), **at_last_report(r), "sold_first": aside["sold_first"],
                "helped": {"late": aside["late"], "late_loans": aside["late_loans"], "cash": gave.get("cash", 0.0), "years": gave.get("years", []), "fees": gave.get("fees", 0.0)}}
        add("loans", int(r["loans"]), fmt_int(r["loans"]), "loans at cutoff"), add("pool", float(r["pool"]), fmt_big(r["pool"]), "balance at cutoff")
        latest(add, row)
        for key, note in (("score", "average credit score"), ("rate", "average interest rate"), ("published_life", "the lender's published loss assumption for the life of the deal"),
                          ("published_to_call", "the published assumption through the expected early payoff of the bonds")):
            if row[key] is not None:
                add(key, float(row[key]), fmt_int(row[key]) if key == "score" else fmt_pct(row[key], 2 if key.startswith("published") else 1), note)
        out.append(row)
    return out


CHECKS = {"loans": "Number of loans", "charge_offs": "Charge-offs", "net_loss": "Net loss"}


def left_out(res: Results, deals: pd.DataFrame, checks: list[dict]) -> list[dict]:
    """Every deal left out, and the check it failed."""
    named = {r.deal: deal_name(r.deal, r.lender, r.lender_name) for r in deals.itertuples()}
    out = []
    for r in checks:
        if r["passes"] or r["deal"] not in named:
            continue
        failed = []
        for key, words in CHECKS.items():
            if r.get(f"{key}_pass") is not False:
                continue
            ours, theirs = r[f"{key}_ours"], r[f"{key}_theirs"]
            show = fmt_int if key == "loans" else fmt_big
            for side, value in (("ours", ours), ("theirs", theirs)):
                res.add(f"left_out.{r['deal']}.{key}.{side}", value, show(value), "overview.left_out", f"{words.lower()}, {'loan files' if side == 'ours' else 'monthly reports'}")
            failed.append({"check": words, "key": f"left_out.{r['deal']}.{key}"})
        out.append({"deal": r["deal"], "name": named[r["deal"]], "failed": failed, "error": r.get("error")})
    return out


def run(res: Results, deals: pd.DataFrame, found: int | None = None, paid_in: pd.DataFrame | None = None) -> dict:
    for prefix in ("data.", "lender.", "deal.", "rule.", "left_out.", "plan."):
        res.drop_prefix(prefix)
    rules(res), not_deals(res), changes(res), notes_read(res), before_the_deal(res, deals)
    if found is None:
        from . import jobs
        found = len(jobs.by_deal(jobs.ALL_FORMS))
    given = {} if paid_in is None else stepped_in(paid_in)
    return {"sizes": sizes(res, deals, found, deals.lender.nunique()), "lenders": lenders(res, deals, given), "deals": each_deal(res, deals, given)}
