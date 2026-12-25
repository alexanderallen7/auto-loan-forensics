"""The weekly job's small files. They hold everything it takes to forecast a deal, without the loan history.

  live/table.json      the loss table, the settings and the ranges (ahead.py), as of the last full run of the study
  live/deals.csv       every deal: lender, credit group, SEC number, pool, first month, and whether it has ended
  live/state.csv       each open deal's balance by credit score band and by how late the loans are
  live/starts.csv      what the table expected a deal to lose over the next 3, 6, 12 and 18 months, at every third month
  live/files.csv       the open deals' monthly loan files over the last year: totals, and the SHA-256 of what was read
  live/filings.csv     every filing that was looked at, and what became of it
  live/forecasts.csv   every forecast, with the day it was made. Rows are only ever added

No cell holds fewer than 30 loans. A forecast is worked out from these files, on the laptop and on a runner
alike, so anyone with the repository gets the same one. The deals' monthly reports are in the site's own
table, site/data/csv/deal_months.csv.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import ahead as A
from . import config, cubes, foresight
from .ingest import deal_months as D
from .ingest import loans as L
from .results import Results, fmt_int, fmt_points
from .sitedata import tidy

LIVE = config.ROOT / "live"
MONTHS = config.SITE_SRC / "data" / "csv" / "deal_months.csv"
MONTH_COLUMNS = ("deal", "month", "filed", "balance_left_usd", "charged_off_usd", "recovered_usd", "net_loss_to_date_usd", "sec_accession")
SHARES = (*(f"at_{m}" for m in A.ENDS[1:]), *(f"{side}_{m}" for m in A.LOOK for side in ("low", "high")), *(f"benchmark_{m}" for m in (*A.SOON, *A.LOOK)))
COLUMNS = {"deals": ("deal", "lender", "credit_group", "sec_cik", "pool_usd", "first_month", "first_age", "ended", "published_loss_share"),
           "state": ("deal", "month", "score_from", "score_to", "late_from", "late_to", "loans", "balance_usd"),
           "starts": ("deal", "month", "in_3", "in_6", "in_12", "in_18"),
           "files": ("deal", "month", "filed", "sec_accession", "sha256", "open_loans", "balance_usd", "late_60_usd", "charged_off_usd"),
           "filings": ("deal", "form", "filed", "sec_accession", "read_on", "became"),
           "forecasts": ("made", "deal", "month", "age", "net", "lender_ratio", "deal_ratio", *SHARES)}
SCORED = (3, 6, 12, 24)                          # months ahead at which stored forecasts are compared with what happened
KEPT_STARTS = 36                                 # months of starting points the lender's ratio and the deal's own can ask for
LOOKED = 60                                      # days of filings, before the study's last day, that count as looked at


class Cell(NamedTuple):
    """Some of a deal's open balance. Score band 0 is no score, and lateness runs from 0, on time, to 4, 90 days or more."""
    score_from: int
    score_to: int
    late_from: int
    late_to: int
    loans: int
    balance: float


@dataclass
class Table:
    """ahead.Table with recoveries taken off already, and the balances behind each rate."""
    rate: np.ndarray                             # group x band x bucket x stage x stretch
    held: np.ndarray
    late_back: np.ndarray
    settings: dict
    ranges: dict
    made: str = ""
    through: str = ""


@dataclass
class Store:
    folder: Path
    months_path: Path
    table: Table
    deals: list[dict]
    state: list[dict]
    starts: list[dict]
    files: list[dict]
    filings: list[dict]
    forecasts: list[dict]
    months: list[dict]                           # the deals' monthly reports

    def save(self) -> None:
        for name, columns in COLUMNS.items():
            write_rows(self.folder / f"{name}.csv", columns, getattr(self, name))
        write_rows(self.months_path, MONTH_COLUMNS, self.months)


# -------------------------------------------------------------------------------- reading, writing
def month_text(period: int) -> str:
    """A month number, year * 12 + month - 1, as 2026-11."""
    return f"{period // 12}-{period % 12 + 1:02d}"


def period_of(text: str) -> int:
    return int(text[:4]) * 12 + int(text[5:7]) - 1


def said(x, digits: int = 5) -> str:
    """A value as the CSV files hold it."""
    x = tidy(x, digits)
    return "" if x is None else str(x)


def rows_of(path: Path) -> list[dict]:
    """A CSV as text, so a row nobody touched is written back exactly as it was."""
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_rows(path: Path, columns: tuple[str, ...], rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, columns, lineterminator="\n")
        w.writeheader(), w.writerows(rows)


def read(folder: Path | None = None, months: Path | None = None) -> Store:
    folder, months = Path(folder or LIVE), Path(months or MONTHS)
    t = json.loads((folder / "table.json").read_text(encoding="utf-8"))
    table = Table(np.array(t["rate"]), np.array(t["held"], float), np.array(t["late_back"]), t["settings"], t["ranges"], t["made"], t["through"])
    return Store(folder, months, table, **{name: rows_of(folder / f"{name}.csv") for name in COLUMNS}, months=rows_of(months))


def grouped(rows: list[dict], *keys: str) -> dict:
    out: dict = {}
    for r in rows:
        out.setdefault(tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]], []).append(r)
    return out


# --------------------------------------------------------------------------------- the state in cells
def cells(loans: np.ndarray, balance: np.ndarray) -> list[Cell]:
    """A deal's open balance by score band (rows) and lateness (columns), in cells of 30 loans or more.

    A kind of lateness with fewer than 30 loans in all is counted with the next better one: as that kind when it
    has 30 loans of its own, and as a range of both when it doesn't. Within each kind, score bands are put
    together until there are enough, and what is left over joins the cell before."""
    least = config.MIN_GROUP
    if loans.sum() < least:
        return []
    out: list[list] = []
    n, b, worst = np.zeros(len(loans)), np.zeros(len(loans)), loans.shape[1] - 1
    for k in range(loans.shape[1] - 1, -1, -1):
        n, b = n + loans[:, k], b + balance[:, k]
        if n.sum() == 0:
            worst = k - 1
        if n.sum() == 0 or (n.sum() < least and k > 0):
            continue
        if loans[:, k].sum() >= least:
            worst = k
        mine: list[list] = []
        first, held, owed = None, 0, 0.0
        for band in np.flatnonzero(n > 0):
            first = int(band) if first is None else first
            held, owed = held + int(n[band]), owed + float(b[band])
            if held >= least:
                mine.append([first, int(band), k, worst, held, owed])
                first, held, owed = None, 0, 0.0
        if held:                                                       # too few left over for a cell of their own
            before = mine or out                                       # only the best kind can be this small by itself
            last = before[-1]
            last[0], last[1], last[2] = min(last[0], first), max(last[1], int(np.flatnonzero(n > 0)[-1])), min(last[2], k)
            last[4], last[5] = last[4] + held, last[5] + owed
        out += mine
        n, b, worst = np.zeros(len(loans)), np.zeros(len(loans)), k - 1
    return [Cell(*c) for c in out]


def path(t: Table, group: int, stage: int, state: list[Cell], written: float) -> np.ndarray:
    """What the table expects of a deal: net loss in dollars, added up to the end of each stretch ahead (ahead.expected).
    A cell made of several groups loses the average of what they lost, weighted by the balances behind the table."""
    rate, held = t.rate[group, :, :, stage], t.held[group, :, :, stage]
    parts = -t.late_back[group, stage] * written
    for c in state:
        block = np.s_[c.score_from:c.score_to + 1, c.late_from:c.late_to + 1]
        weight = held[block] + 1e-9
        parts = parts + (weight * rate[block]).sum((0, 1)) / weight.sum((0, 1)) * c.balance
    return np.concatenate([[0.0], np.cumsum(parts)])


def cells_of(rows: list[dict]) -> list[Cell]:
    return [Cell(*(int(r[k]) for k in ("score_from", "score_to", "late_from", "late_to", "loans")), float(r["balance_usd"])) for r in rows]


def state_rows(deal: str, month: str, state: list[Cell]) -> list[dict]:
    return [{"deal": deal, "month": month, **{k: str(getattr(c, k)) for k in ("score_from", "score_to", "late_from", "late_to", "loans")}, "balance_usd": str(round(c.balance))} for c in state]


def start_row(deal: str, month: str, expects: np.ndarray) -> dict:
    return {"deal": deal, "month": month, **{f"in_{m}": str(round(float(expects[j + 1]))) for j, m in enumerate(cubes.STRETCHES[:4])}}


def year_off(store: Store, deal: str, period: int) -> float:
    """What a deal charged off over the 12 months to a month. The monthly report says it, and the loan files say it for Ally,
    whose reports print only the net figure."""
    months = {month_text(p) for p in range(period - A.YEAR + 1, period + 1)}
    told = {r["month"]: r["charged_off_usd"] for r in store.months if r["deal"] == deal and r["month"] in months}
    filed = {r["month"]: r["charged_off_usd"] for r in store.files if r["deal"] == deal and r["month"] in months}
    return sum(float(told.get(m) or filed.get(m) or 0) for m in months)


# ------------------------------------------------------------------------------------- forecasts
def history(store: Store) -> A.History:
    """The deals and their reports in the shape ahead.py works with. The parts that need loans stay empty."""
    scored = [r for r in store.deals if r["credit_group"]]
    months, book = grouped(store.months, "deal"), {}
    for r in store.deals:
        rows = [m for m in months.get(r["deal"], []) if m["net_loss_to_date_usd"]]
        if not rows:
            continue
        pool, blank = float(r["pool_usd"]), np.full(len(rows), np.nan)
        age = np.array([period_of(m["month"]) for m in rows]) - period_of(r["first_month"]) + int(r["first_age"])
        filed = np.maximum.accumulate(np.array([m["filed"] for m in rows], "datetime64[D]"))
        book[r["deal"]] = foresight.Deal(r["deal"], r["lender"], r["credit_group"] or None, None, None, pool, r["ended"] == "True", age,
                                         np.array([float(m["net_loss_to_date_usd"]) for m in rows]) / pool, blank, blank, filed, None)
    each = lambda name, kind: np.array([kind(r[name]) for r in scored])
    return A.History([r["deal"] for r in scored], each("lender", str), each("credit_group", A.GROUPS.index), each("pool_usd", float), each("first_month", period_of), each("first_age", int), book)


def forecast(store: Store, h: A.History, day: dt.date) -> pd.DataFrame:
    """ahead.forecast, from the small files, for every open deal whose balances are there for the month it last reported."""
    now, state = A.on(h, day), grouped(store.state, "deal", "month")
    calendar = [month_text(h.first_period[d] + m - 1) for d, m in zip(now.deal, now.month)] if len(now) else []
    keep = [(n, c) in state for n, c in zip(now["name"], calendar)] if len(now) else []
    if not any(keep):
        return pd.DataFrame()
    now = now.assign(calendar=calendar)[keep].reset_index(drop=True)
    ahead_ = np.stack([path(store.table, h.group[r.deal], int(A.stage_of(r.age)), cells_of(state[r.name, r.calendar]), year_off(store, r.name, period_of(r.calendar))) for r in now.itertuples(index=False)])
    place = {name: i for i, name in enumerate(h.names)}
    starts = [r for r in store.starts if r["deal"] in place]
    ds = np.array([place[r["deal"]] for r in starts], int)
    ms = np.array([period_of(r["month"]) for r in starts], int) - h.first_period[ds] + 1
    hoped = np.array([[0.0, *(float(r[f"in_{m}"]) for m in cubes.STRETCHES[:4]), *[float(r["in_18"])] * (A.PARTS - 4)] for r in starts]).reshape(-1, A.PARTS + 1)
    some, row = A.lately(h, day, ds, ms), {(int(d), int(m)): i for i, (d, m) in enumerate(zip(ds, ms))}
    deal, then = now.deal.to_numpy(), A.year_before(now.month.to_numpy())
    known = [row.get((int(d), int(m))) for d, m in zip(deal, then)]
    since = np.stack([np.full(A.PARTS + 1, np.nan) if i is None else hoped[i] for i in known])
    before = A.at(since, now.age.to_numpy() - A.age_at(h, deal, then))
    lender, itself = A.ratios(h, now, ds[some], ms[some], A.at(hoped[some], A.YEAR), before)
    return A.laid_out(h, day, now, ahead_, lender, itself, store.table.settings, store.table.ranges).assign(calendar=now.calendar)


def add_forecasts(store: Store, made: pd.DataFrame) -> list[dict]:
    """Keep the forecasts of the deals that reported a month more since their last one. Nothing stored before changes."""
    last: dict[str, int] = {}
    for r in store.forecasts:
        last[r["deal"]] = max(last.get(r["deal"], 0), int(r["age"]))
    new = [{"made": str(r["made"])[:10], "deal": r["deal"], "month": r["calendar"], "age": str(r["age"]), **{k: said(r[k], 6) for k in ("net", "lender_ratio", "deal_ratio", *SHARES)}}
           for r in made.to_dict("records") if r["age"] > last.get(r["deal"], 0)]
    store.forecasts += new
    return new


def _numbers(rows: list[dict]) -> pd.DataFrame:
    """Stored forecasts with their numbers as numbers."""
    t = pd.DataFrame(rows, columns=COLUMNS["forecasts"])
    text = ("made", "deal", "month")
    t = t.assign(**{c: pd.to_numeric(t[c]) for c in t if c not in text})
    return t.assign(made=[dt.date.fromisoformat(d) for d in t.made])


def current(store: Store) -> pd.DataFrame:
    """The last forecast made for each deal still open."""
    lender = {r["deal"]: r["lender"] for r in store.deals if r["ended"] != "True"}
    last = {r["deal"]: r for r in store.forecasts if r["deal"] in lender}
    t = _numbers(list(last.values()))
    return t.assign(lender=[lender[d] for d in t.deal])


def beside_published(store: Store) -> dict[str, int]:
    """The open deals whose lender published a loss for their whole life: how many have lost more than that already, and how
    many are forecast to by the end."""
    told, now = {r["deal"]: float(r["published_loss_share"]) for r in store.deals if r["published_loss_share"]}, current(store)
    now = now[now.deal.isin(told)]
    number = now.deal.map(told).to_numpy(float)
    return {"deals": len(now), "above": int((now.net > number).sum()), "above_end": int((now[f"at_{A.END}"] > number).sum())}


def scores(store: Store, h: A.History) -> pd.DataFrame:
    """Every stored forecast that has come due: what it said, what the benchmark said and what happened. A deal that has
    ended stays at its last figure."""
    out = []
    for r in _numbers(store.forecasts).to_dict("records"):
        for months in SCORED:
            actual = h.book[r["deal"]].at(r["age"] + months) if r["deal"] in h.book else None
            if actual is not None and h.book[r["deal"]].last > r["age"]:
                out.append({"made": r["made"], "deal": r["deal"], "months": months, "forecast": r[f"at_{months}"], "benchmark": r[f"benchmark_{months}"], "actual": actual})
    t = pd.DataFrame(out, columns=["made", "deal", "months", "forecast", "benchmark", "actual"])
    return t.assign(miss=(t.forecast - t.actual).abs(), benchmark_miss=(t.benchmark - t.actual).abs())


# ------------------------------------------------------------------------- written by the full study
def against(res: Results, exact: pd.DataFrame, files: pd.DataFrame) -> float:
    """How far the forecasts from the small files sit from the ones made with every loan file on the same day."""
    both = exact.merge(files, on=["deal", "age"], suffixes=("", "_files"), validate="one_to_one")
    if len(both) != len(exact):
        raise ValueError(f"{len(exact) - len(both)} open deals have no forecast from the small files")
    gaps = np.concatenate([(both[f"at_{m}"] - both[f"at_{m}_files"]).abs().to_numpy() for m in A.ENDS[1:]])
    add = lambda key, value, text, note: res.add(f"open.files.{key}", value, text, "live.against", note)
    add("deals", len(both), fmt_int(len(both)), "open deals forecast twice: from the weekly job's small files, and from every loan file")
    add("worst", float(gaps.max()), fmt_points(gaps.max(), 2), "largest difference between the two, at any number of months ahead"), add("typical", float(gaps.mean()), fmt_points(gaps.mean(), 3), "average difference")
    return float(gaps.max())


def last_year(deal: str, day: dt.date) -> list[dict]:
    """A deal's last 12 monthly loan files public by a day, with their totals, from the lake. What they charged off is
    only there when the deal's reports don't say."""
    listing = pq.read_table(L.FILES / f"{deal}.parquet", columns=["period", "filed", "accession", "sha256", "role"]).to_pandas()
    listing = listing[(listing.role == "month") & (listing.filed <= day)].sort_values("period").tail(A.YEAR)
    first = L.notes_of(deal)["first_period"]
    late = pq.read_table(cubes.OUT / "late" / f"{deal}.parquet", columns=["month", "bucket", "loans", "balance", "chargeoff"]).to_pandas()
    off, late = late.groupby("month").chargeoff.sum() / 100, late[late.bucket >= 0]
    told = pq.read_table(D.DEAL_MONTHS / f"{deal}.parquet", columns=["charged_off"])["charged_off"].null_count == 0
    whole, behind = late.groupby("month")[["loans", "balance"]].sum(), late[late.bucket >= 3].groupby("month").balance.sum()
    out = []
    for r in listing.itertuples():
        m = r.period - first + 1
        out.append({"deal": deal, "period": r.period, "filed": r.filed, "accession": r.accession, "sha256": r.sha256, "open_loans": int(whole.loans.get(m, 0)),
                    "balance": whole.balance.get(m, 0) / 100, "late_60": behind.get(m, 0) / 100, "charged_off": None if told else off.get(m, 0)})
    return out


def file_row(deal: str, period: int, filed, accession: str, sha256: str, open_loans: int, balance: float, late_60: float, charged_off: float | None) -> dict:
    """One line of files.csv. How many loans are open, and how much of it is late, is left blank below 30 loans."""
    few = open_loans < config.MIN_GROUP
    return {"deal": deal, "month": month_text(period), "filed": str(filed)[:10], "sec_accession": accession, "sha256": sha256, "open_loans": "" if few else str(open_loans),
            "balance_usd": str(round(balance)), "late_60_usd": "" if few else str(round(late_60)), "charged_off_usd": "" if charged_off is None or charged_off != charged_off else str(round(charged_off))}


def export(h: A.History, deals: pd.DataFrame, study: dict, day: dt.date, files: pd.DataFrame, filings: pd.DataFrame, read_on: dt.date, folder: Path | None = None, months: Path | None = None) -> Store:
    """Write the small files from the full history, using what was public on a day. `study` is what ahead.run returned, `files`
    the open deals' loan files over the last year (last_year) and `filings` the SEC's list of what they filed, read on the day
    `read_on`."""
    folder, period = Path(folder or LIVE), A.due(day)
    settings = {k: study["settings"][k] for k in ("window", "lender", "deal")}
    t = A.fit(h, day, settings["window"])
    folder.mkdir(parents=True, exist_ok=True)
    digits = lambda x, n: json.loads(json.dumps(x.tolist()), parse_float=lambda s: float(f"{float(s):.{n}g}"))
    (folder / "table.json").write_text(json.dumps({"made": str(day), "through": month_text(period), "settings": settings, "ranges": {k: list(v) for k, v in study["spread"].items()}, "rate": digits(t.loss - t.back, 7),
                                                   "late_back": digits(t.late_back, 7), "held": np.round(t.held).astype(np.int64).tolist()}, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    store = read(folder, months)
    known = {deal: rows.period.max() for deal, rows in files.groupby("deal")}
    ended = {r.deal: bool(r.ended) and r.last_filed <= day for r in deals.itertuples()}
    store.deals = [{"deal": r.deal, "lender": r.lender, "credit_group": r.credit_group or "", "sec_cik": str(int(r.cik)), "pool_usd": str(round(float(r.pool), 2)), "first_month": month_text(int(r.first_period)),
                    "first_age": str(int(r.first_months)), "ended": str(ended[r.deal]), "published_loss_share": said(getattr(r, "published_life", None))} for r in deals.sort_values("deal").itertuples()]
    store.files = [file_row(r.deal, r.period, r.filed, r.accession, r.sha256, r.open_loans, r.balance, r.late_60, r.charged_off) for r in files.sort_values(["deal", "period"]).itertuples()]
    recent = filings[(filings.filed <= day) & (filings.filed > day - dt.timedelta(days=LOOKED))].sort_values(["filed", "deal", "accession"])
    store.filings = [{"deal": r.deal, "form": r.form, "filed": str(r.filed)[:10], "sec_accession": r.accession, "read_on": str(read_on), "became": "in the study"} for r in recent.itertuples()]

    # The balances at each start month of the last three years, and at the month each open deal last reported and after it.
    run = np.concatenate([np.zeros((len(h.names), 1)), np.cumsum(h.off, axis=1)], axis=1)
    reported = {r.deal: r.month for r in A.on(h, day).itertuples()}
    late = h.late.assign(period=h.first_period[h.late.deal] + h.late.month - 1)
    newest = np.array([known.get(n, 0 if not ended[n] else 10**6) for n in h.names])
    late = late[late.period <= newest[late.deal]]
    is_start = (late.month % cubes.EVERY == 0) & (late.period > period - KEPT_STARTS)
    is_now = late.month >= late.deal.map(reported).fillna(10**6)
    store.state, store.starts = [], []
    for (d, m, p), part in late[is_start | is_now].groupby(["deal", "month", "period"]):
        loans, balance = np.zeros((A.BANDS, A.BUCKETS)), np.zeros((A.BANDS, A.BUCKETS))
        loans[part.band, part.bucket], balance[part.band, part.bucket] = part.loans, part.balance
        got, name = cells(loans, balance), h.names[d]
        if d in reported and m >= reported[d]:
            store.state += state_rows(name, month_text(p), got)
        if m % cubes.EVERY == 0 and p > period - KEPT_STARTS:
            written = run[d, m + 1] - run[d, max(m + 1 - A.YEAR, 0)]
            store.starts.append(start_row(name, month_text(p), path(store.table, h.group[d], int(A.stage_of(A.age_at(h, np.array([d]), np.array([m]))[0])), got, written)))
    store.save()
    store = read(folder, months)                                       # the forecasts come from the files, as they will every week
    made = forecast(store, h, day)
    if len(made):
        add_forecasts(store, made)
    store.save()
    return store
