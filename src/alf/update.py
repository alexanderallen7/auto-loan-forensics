"""The weekly update: python -m alf update.

It asks the SEC's index for filings by the deals it knows, reads each new loan file and monthly report once,
keeps the added-up balances in live/, makes a forecast for every deal with a new month, scores the forecasts
that came due, and moves the site's files and numbers on. It needs nothing but the repository, so a GitHub
runner and a laptop do the same thing.

live/filings.csv says what became of each filing. One that did not come down is tried again the next time. One
that came down and can't be right (a balance that grew, a loss that jumped, a layout the parser doesn't know)
is left out with the reason, and python -m alf update --again reads it once more after the reason is fixed.

With --push it also commits its files and pushes them, once the site has been built and every number on it has
been checked.
"""
from __future__ import annotations

import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa

from . import ahead as A
from . import config, cubes, groups, live, overview, repo, sitedata
from .deals import QUIET_DAYS, month_end
from .ingest import absee, documents
from .ingest import deal_months as D
from .ingest import index as ix
from .ingest import loans as L
from .results import Results, fmt_big, fmt_int, fmt_pct, fmt_points
from .sec.client import Client, NotFound

FORMS = ("ABS-EE", "ABS-EE/A", "10-D", "10-D/A")
BACK = 10                                        # days before the newest filing seen to look at again, for late index rows
GIVE_UP = 60                                     # days a filing that does not come down is tried for
SILENT = 3                                       # this many filings and none of them came down: the SEC isn't answering
NEW_QUARTER = 7                                  # days into a quarter in which the SEC may not have its index up yet
READ, OLDER, LATER, OUT = "read", "an older month", "not read yet: ", "left out: "
LAPTOP = "The same update runs from a laptop: python -m alf update --push"
WORKERS = 3
# What no deal has done in the 18,422 one-month steps on file, with room to spare.
GREW, FELL = 1.002, 0.6                          # this month's balance over last month's
LOSS_STEP = (-0.005, 0.03)                       # a month's net loss, as a share of the pool at cutoff
APART = 0.005                                    # between the loan file's balance and the report's, as a share of the pool at cutoff
SCORED = 0.5                                     # loans with a credit score, in a deal that has them


class NoAnswer(RuntimeError):
    """The SEC gave neither its list of filings nor any of the filings on it, so there is nothing to go by."""


class CannotBeRight(ValueError):
    """A filing that came down and says something that can't be true."""


@dataclass
class Outcome:
    read: int = 0
    forecasts: int = 0
    trouble: list[str] = field(default_factory=list)        # left out, and why
    waiting: list[str] = field(default_factory=list)        # did not come down
    new_deals: list[str] = field(default_factory=list)

    @property
    def fine(self) -> bool:
        return len(self.trouble) + len(self.waiting) <= max(2, (self.read + len(self.trouble) + len(self.waiting)) / 10)


@dataclass
class Balances:
    """One month's loan file, added up."""
    period: int
    loans: np.ndarray                            # band x lateness
    balance: np.ndarray                          # dollars
    scored: float
    sha256: str
    written_off: float

    @property
    def total(self) -> float:
        return float(self.balance.sum())


# ------------------------------------------------------------------------------------- what is new
def listed(client: Client, store: live.Store, today: dt.date, again: bool = False) -> tuple[list[dict], list[str]]:
    """The filings of known deals still to be read, oldest first, and the deals that are not known yet. `again` asks
    for the ones that were left out as well."""
    day = dt.date.fromisoformat
    first = min(day(r["filed"]) for r in store.filings)
    open_ = [r for r in store.filings if (r["became"].startswith(LATER) or again and r["became"].startswith(OUT)) and (today - day(r["filed"])).days <= GIVE_UP]
    seen = {r["sec_accession"] for r in store.filings} - {r["sec_accession"] for r in open_}
    since = min(max(day(r["filed"]) for r in store.filings) - dt.timedelta(days=BACK), *(day(r["filed"]) for r in open_), today)
    tables = []
    for q in ix.quarters(today, (since.year, (since.month + 2) // 3)):
        try:
            tables.append(ix.read(client, *q))
        except NotFound as err:                               # skipped while the quarter is new. The one before it is always asked for as well
            if (today - dt.date(q[0], 3 * q[1] - 2, 1)).days >= NEW_QUARTER:
                raise NoAnswer(f"no index at {err}. {LAPTOP}") from err
        except RuntimeError as err:
            raise NoAnswer(f"the SEC did not give this computer its index ({err}). {LAPTOP}") from err
    index = pa.concat_tables(tables)
    known = {int(r["sec_cik"]): r["deal"] for r in store.deals}
    rows = {r["accession"]: {**r, "deal": known[r["cik"]]} for r in index.to_pylist() if r["cik"] in known and r["form"] in FORMS and r["filed"] >= first and r["accession"] not in seen}
    others = {t.deal: t for t in ix.sort_out(index)[1].values() if t.deal not in known.values()}
    return sorted(rows.values(), key=lambda r: (r["filed"], r["accession"])), [overview.deal_name(t.deal, t.lender, ix.BY_SLUG[t.lender].name) for _, t in sorted(others.items())]


# ----------------------------------------------------------------------------------- one filing
def add_up(files: list[L.File]) -> Balances:
    """A month's loan file as balances by credit score band and lateness. Lender rules are not needed for that: the
    balances sit within about 0.3% of the study's at every lender (docs/data_notes.md)."""
    f = max(L._joined(files), key=lambda f: f.period)
    c = f.batch.columns
    end = np.maximum(L._cents(c["end_balance"]).astype(np.int64), 0)
    open_ = end > 0
    band = groups.score_band(c["score"]) + 1
    cell = (band * A.BUCKETS + cubes.lateness(c["days_late"]))[open_]
    table = lambda weights=None: np.bincount(cell, weights, minlength=A.BANDS * A.BUCKETS).reshape(A.BANDS, A.BUCKETS)
    return Balances(f.period, table(), table(end[open_] / 100), float((band[open_] > 0).mean()) if open_.any() else 1.0, f.sha256, written_off(c, end))


def written_off(c: dict, end: np.ndarray) -> float:
    """What a lender that files charge-offs net wrote off, before anything came back: the balance that left a
    charged-off loan and was not paid (rules.alike). Only Ally's reports leave it out."""
    off, code = L._cents(c["chargeoff"]).astype(np.int64), np.where(c["zero_code"] == L.M, 0, c["zero_code"])
    left = np.maximum(L._cents(c["begin_balance"]).astype(np.int64), 0) - end - L._cents(c["principal"])
    event = (off > 0) | (off == 0) & ((code & absee.BIT[4]) > 0) & (end <= 0)
    return float(np.maximum(left, 0)[event].sum()) / 100


def fetch(client: Client, row: dict):
    """One filing's contents, or the reason it did not come down."""
    try:
        return add_up(L.fetch(client, row, ("obligorCreditScore",))) if row["form"] in ix.LOAN_FORMS else documents.fetch(client, row)
    except L.NoLoanFile as err:
        return CannotBeRight(str(err))
    except Exception as err:                                  # noted, and tried again on the next run
        return CannotBeRight(f"could not be read: {err}") if "no report found" in str(err) else RuntimeError(f"{type(err).__name__} {str(err)[:140]}")


def _dollars(x: float) -> str:
    return fmt_big(x)


def _name(period: int) -> str:
    return overview.month_in_words(period)


def _steady(balance: float, before: float | None) -> None:
    """Stop at a balance that grew, or that fell by more than 40% and isn't gone."""
    if before and balance > before * GREW:
        raise CannotBeRight(f"its balance grew from {_dollars(before)} to {_dollars(balance)}")
    if before and 0 < balance < before * FELL:
        raise CannotBeRight(f"its balance fell from {_dollars(before)} to {_dollars(balance)} in a month")


def _agree(in_file: float | None, in_report: float | None, pool: float) -> None:
    if in_file and in_report and abs(in_file - in_report) > APART * pool:
        raise CannotBeRight(f"the loan file says {_dollars(in_file)} was still owed and the report says {_dollars(in_report)}")


def _number(text: str) -> float | None:
    return float(text) if text else None


def take_balances(store: live.Store, row: dict, got: Balances) -> str:
    """Put a month's balances in the store. Returns what became of the filing."""
    deal = next(r for r in store.deals if r["deal"] == row["deal"])
    pool, mine = float(deal["pool_usd"]), {live.period_of(r["month"]): r for r in store.files if r["deal"] == row["deal"]}
    if got.period == L.M or month_end(got.period) >= row["filed"]:
        raise CannotBeRight("it names no month" if got.period == L.M else f"the month it covers, {_name(got.period)}, had not ended when it was filed")
    if mine and got.period < max(mine):
        return OLDER
    _steady(got.total, next((float(mine[p]["balance_usd"]) for p in sorted(mine, reverse=True) if p < got.period), None))
    if deal["credit_group"] and got.scored < SCORED:
        raise CannotBeRight(f"only {fmt_pct(got.scored, 0)} of its loans have a credit score")
    month = live.month_text(got.period)
    told = [r for r in store.months if r["deal"] == row["deal"]]
    _agree(got.total, next((_number(r["balance_left_usd"]) for r in told if r["month"] == month), None), pool)
    silent = bool(told) and not any(r["charged_off_usd"] for r in told)
    store.state = [r for r in store.state if (r["deal"], r["month"]) != (row["deal"], month)] + live.state_rows(row["deal"], month, live.cells(got.loans, got.balance))
    store.files = [r for r in store.files if (r["deal"], r["month"]) != (row["deal"], month)]
    store.files.append(live.file_row(row["deal"], got.period, row["filed"], row["accession"], got.sha256, int(got.loans.sum()), got.total, float(got.balance[:, 3:].sum()), got.written_off if silent else None))
    store.state.sort(key=lambda r: (r["deal"], r["month"])), store.files.sort(key=lambda r: (r["deal"], r["month"]))
    return READ


def take_report(store: live.Store, row: dict, docs: list[dict]) -> str:
    """Put a monthly report in the store. Returns what became of the filing."""
    deal = next(r for r in store.deals if r["deal"] == row["deal"])
    pool = float(deal["pool_usd"])
    known = {live.period_of(r["month"]): {"period": live.period_of(r["month"]), "times_filed": 1, "pool_original": pool, "pool_start": None, "pool_end": _number(r["balance_left_usd"]), "charged_off": None, "other_loss": None,
                                          "recovered": None, "net_loss": _number(r["net_loss_to_date_usd"]), "cum_net_loss": _number(r["net_loss_to_date_usd"]), "accession": r["sec_accession"]} for r in store.months if r["deal"] == row["deal"]}
    rows, unread = D.parse(row["deal"], pa.Table.from_pylist(docs, documents.SCHEMA), known)
    if unread:
        raise CannotBeRight(f"could not be read: {unread[0].split(': ', 1)[-1]}")
    new = next(r for r in rows if r["accession"] == row["accession"])
    period = new["period"]
    before = max((p for p in known if p < period), default=None)
    if before is not None:
        D.fill([known[before], new])                          # a lender that prints no running total: the last one plus the month
    left, total = new["pool_end"], new["cum_net_loss"]
    if left is None or total is None:
        raise CannotBeRight("could not be read: it gives no " + ("closing balance" if left is None else "running total of net losses"))
    if before is not None:
        _steady(left, known[before]["pool_end"])
        step = (total - (known[before]["cum_net_loss"] or 0)) / pool / (period - before)
        if not LOSS_STEP[0] <= step <= LOSS_STEP[1]:
            raise CannotBeRight(f"its net loss moves by {fmt_pct(step, 2)} of the pool in a month")
    month = live.month_text(period)
    _agree(next((_number(r["balance_usd"]) for r in store.files if (r["deal"], r["month"]) == (row["deal"], month)), None), left, pool)
    line = dict(zip(live.MONTH_COLUMNS, (row["deal"], month, str(row["filed"]), *(live.said(new[k]) for k in ("pool_end", "charged_off", "recovered", "cum_net_loss")), row["accession"])))
    at = [i for i, r in enumerate(store.months) if r["deal"] == row["deal"] and r["month"] <= month]
    if at and store.months[at[-1]]["month"] == month:
        store.months[at[-1]] = line
    else:
        store.months.insert(at[-1] + 1 if at else len(store.months), line)
    return READ


# ---------------------------------------------------------------------------------- what follows
def add_starts(store: live.Store, h: A.History) -> None:
    """At every third month, keep what the table expects the deal to lose from here. Next year's ratios need it."""
    place, have = {n: i for i, n in enumerate(h.names)}, {(r["deal"], r["month"]) for r in store.starts}
    reported = {(r["deal"], r["month"]) for r in store.months}
    for (deal, month), rows in live.grouped(store.state, "deal", "month").items():
        if deal not in place or (deal, month) in have or (deal, month) not in reported:
            continue
        d, period = place[deal], live.period_of(month)
        m = period - h.first_period[d] + 1
        if m % cubes.EVERY == 0:
            stage = int(A.stage_of(A.age_at(h, np.array([d]), np.array([m]))[0]))
            store.starts.append(live.start_row(deal, month, live.path(store.table, h.group[d], stage, live.cells_of(rows), live.year_off(store, deal, period))))
    store.starts.sort(key=lambda r: (r["deal"], r["month"]))


def close(store: live.Store, touched: set[str]) -> set[str]:
    """Mark the deals that have ended: the pool is gone, or nothing was filed for 75 days, counting filings that did not
    come down. Returns the deals whose mark changed."""
    newest: dict[str, str] = {}
    for r in (*store.months, *store.files, *store.filings):
        newest[r["deal"]] = max(newest.get(r["deal"], ""), r["filed"])
    left = {r["deal"]: r["balance_left_usd"] for r in store.months}
    last, changed = dt.date.fromisoformat(max(newest.values())), set()
    for r in store.deals:
        deal, was = r["deal"], r["ended"]
        gone = left.get(deal, "") != "" and float(left[deal]) <= 0
        quiet = (last - dt.date.fromisoformat(newest[deal])).days > QUIET_DAYS
        if was != "True" or deal in touched:
            r["ended"] = str(gone or quiet)
        if r["ended"] != was:
            changed.add(deal)
    return changed


def trim(store: live.Store) -> None:
    """A deal's balances are kept for the month of its last report, and any month after it."""
    reported = {r["deal"]: r["month"] for r in store.months}
    ended = {r["deal"] for r in store.deals if r["ended"] == "True"}
    newest = {r["deal"]: r["month"] for r in store.state}
    store.state = [r for r in store.state if r["deal"] not in ended and r["month"] >= min(reported.get(r["deal"], ""), newest[r["deal"]])]


# ------------------------------------------------------------------------------------- the site
def standing(store: live.Store, deal: dict) -> dict:
    """Where a deal stands at its last report. If that month's loan file is not in yet, the late loans are the month before's."""
    mine = [r for r in store.months if r["deal"] == deal["deal"]]
    last, pool, period = mine[-1], float(deal["pool_usd"]), live.period_of(mine[-1]["month"])
    net = next((float(r["net_loss_to_date_usd"]) for r in reversed(mine) if r["net_loss_to_date_usd"]), None)
    return {"age": period - live.period_of(deal["first_month"]) + int(deal["first_age"]), "last": _name(period), "ended": deal["ended"] == "True", "net_loss": net, "net_loss_share": None if net is None else net / pool,
            "pool_left": float(last["balance_left_usd"]) / pool if last["balance_left_usd"] else None, "late_60": next((late_share(f) for f in reversed(store.files) if f["deal"] == deal["deal"] and f["month"] <= last["month"]), None)}


def late_share(f: dict) -> float | None:
    """The balance 60 or more days late in a month's loan file, as a share of the balance still open."""
    return float(f["late_60_usd"]) / float(f["balance_usd"]) if f["late_60_usd"] and float(f["balance_usd"] or 0) > 0 else None


def _months(one: dict, store: live.Store, deal: dict) -> dict:
    """The month lists of a deal's page, with the months that were read since."""
    pool, first, age = float(deal["pool_usd"]), live.period_of(deal["first_month"]), int(deal["first_age"])
    by_month = {p: {k: v[i] for k, v in one["months"].items()} for i, p in enumerate(one["months"]["month"])}
    share = lambda text: float(text) / pool if text else None
    for r in store.months:
        p = live.period_of(r["month"])
        if r["deal"] != deal["deal"] or p in by_month and by_month[p]["accession"] == r["sec_accession"]:
            continue
        by_month[p] = {"age": p - first + age, "month": p, "net": share(r["net_loss_to_date_usd"]), "left": share(r["balance_left_usd"]), "charged_off": _number(r["charged_off_usd"]), "recovered": _number(r["recovered_usd"]),
                       "late_60": by_month.get(p, {}).get("late_60"), "filed": r["filed"], "accession": r["sec_accession"]}
    for f in store.files:
        p = live.period_of(f["month"])
        if f["deal"] == deal["deal"] and p in by_month and (by_month[p]["late_60"] is None or f["filed"] > store.table.made):
            by_month[p]["late_60"] = late_share(f)
    return {k: [by_month[p][k] for p in sorted(by_month)] for k in one["months"]}


def move_site(store: live.Store, data: Path, touched: set[str]) -> dict[str, dict]:
    """Bring the site's files up to the store for some deals. Returns where each of them stands."""
    from .sitebuild import read_json
    now = live.current(store)
    ahead_, info = {r["deal"]: r for r in now.to_dict("records")}, {r["deal"]: r for r in store.deals}
    stands = {d: standing(store, info[d]) for d in sorted(touched)}
    table = read_json(data / "deals.json")
    facts = [dict(zip(table["columns"], r)) for r in table["rows"]]
    lines: dict[str, dict] = {}
    for f in facts:
        if f["deal"] in stands:
            f.update({k: v for k, v in stands[f["deal"]].items() if k in f})
    if stands:
        sitedata.write("deals", table | {"rows": [[f[c] for c in table["columns"]] for f in facts]}, data)
    for deal, s in stands.items():
        one = read_json(data / "deals" / f"{deal}.json")
        one |= s | {"months": _months(one, store, info[deal]), "ahead": ahead_.get(deal)}
        sitedata.write(f"deals/{deal}", one, data)
        lines[deal] = {"ended": s["ended"], "age": [a for a, v in zip(one["months"]["age"], one["months"]["net"]) if v is not None], "net": [round(v, config.PLACES) for v in one["months"]["net"] if v is not None]}
    for lender in {info[d]["lender"] for d in stands}:
        page = read_json(data / "lenders" / f"{lender}.json")
        page["rows"] = [[f[c] for c in page["columns"]] for f in facts if f["lender"] == lender]
        page["lines"] = [x | lines.get(x["deal"], {}) for x in page["lines"]]
        sitedata.write(f"lenders/{lender}", page, data)
    if stands:
        columns = {"months": "age", "ended": "ended", "net_loss_share": "net_loss_share", "balance_left_share": "pool_left", "late_60_share": "late_60"}
        rows = live.rows_of(data / "csv" / "deals.csv")
        for r in rows:
            if r["deal"] in stands:
                r.update({c: live.said(stands[r["deal"]][k]) for c, k in columns.items()})
        live.write_rows(data / "csv" / "deals.csv", tuple(rows[0]), rows)
        sitedata.write("open", sitedata.open_page(now, facts), data)
        sitedata.save_csv("open_deals.csv", sitedata.open_table(now, facts), data)
    return stands


def publish(store: live.Store, h: A.History, data: Path, registry: Path, stands: dict[str, dict], checked: dt.date, new_deals: list[str], fresh: bool = False) -> None:
    """Register the numbers that moved, the running score of the stored forecasts, and what the pages say about the update.
    `fresh` starts the registry over, after a full run of the study."""
    res = Results(registry) if fresh else Results.load(registry)
    keep = lambda key: key.startswith("live.deal.") and key.split(".")[2] not in stands
    res.entries = {k: v for k, v in res.entries.items() if keep(k)}
    for deal, row in stands.items():
        overview.latest(lambda key, value, text, note: res.add(f"live.deal.{deal}.{key}", value, text, "update.publish", note), row)
    add = lambda key, value, text, note: res.add(f"live.{key}", value, text, "update.publish", note)
    add("checked", str(checked), overview.in_words(checked), "day the SEC's index was last checked for new filings")
    n = sum(r["ended"] != "True" for r in store.deals)
    add("data.deals_open", n, fmt_int(n), "deals still reporting")
    n = len(live.current(store))
    add("followed", n, fmt_int(n), "deals still reporting that have a forecast. A deal whose files give no credit scores has none")
    beside = live.beside_published(store)
    for key, note in (("deals", "deals still reporting that have a forecast and a loss their lender published for their whole life"), ("above", "how many of them have already lost more than that"), ("above_end", "how many are forecast to by the end")):
        add(f"published.{key}", beside[key], fmt_int(beside[key]), note)
    n = sum(r["became"] == READ for r in store.filings)
    add("filings", n, fmt_int(n), "filings read since the study was last run in full")
    scored, months = live.scores(store, h), []
    add("scored", len(scored), fmt_int(len(scored)), "stored forecasts that have come due")
    for ahead_, part in scored.groupby("months"):
        months.append(int(ahead_))
        add(f"month{ahead_}.scored", len(part), fmt_int(len(part)), f"stored forecasts scored {ahead_} months later")
        add(f"month{ahead_}.miss", float(part.miss.mean()), fmt_points(part.miss.mean(), 2), "their average miss")
        add(f"month{ahead_}.benchmark", float(part.benchmark_miss.mean()), fmt_points(part.benchmark_miss.mean(), 2), "the development factor's average miss")
    res.save()
    due = min((live.period_of(r["month"]) for r in store.forecasts), default=None)
    sitedata.write("live", {"checked": checked, "since": min((r["made"] for r in store.forecasts), default=None), "new_deals": new_deals, "scored": len(scored), "by_months": months,
                            "first_due": _name(due + live.SCORED[0]) if due is not None and not months else None}, data)


# ---------------------------------------------------------------------------------- the whole thing
def run(client: Client, today: dt.date, folder: Path | None = None, data: Path | None = None, registry: Path | None = None, say=print, again: bool = False) -> Outcome:
    """Everything above, in order. The small files are written last, so a run that stops half way is simply done again."""
    data, registry = Path(data or config.SITE_SRC / "data"), Path(registry or config.LIVE_JSON)
    store = live.read(folder, data / "csv" / "deal_months.csv")
    todo, new_deals = listed(client, store, today, again)
    out, touched = Outcome(new_deals=new_deals), set()
    say(f"update: {some(len(todo), 'filing')} to read, from {some(len({r['deal'] for r in todo}), 'deal')}")
    store.filings = [r for r in store.filings if r["sec_accession"] not in {t["accession"] for t in todo}]
    with ThreadPoolExecutor(WORKERS) as pool:
        for i, (row, got) in enumerate(zip(todo, pool.map(lambda r: fetch(client, r), todo)), 1):
            name = f"{row['deal']} {row['form']} {row['accession']}"
            try:
                if isinstance(got, Exception):
                    raise got
                became = take_balances(store, row, got) if isinstance(got, Balances) else take_report(store, row, got)
                out.read += became == READ
                touched.add(row["deal"])
            except CannotBeRight as err:
                became = f"{OUT}{err}"
                out.trouble.append(f"{name}: {err}")
            except RuntimeError as err:
                became = f"{LATER}{err}"
                out.waiting.append(f"{name}: {err}")
            store.filings.append({"deal": row["deal"], "form": row["form"], "filed": str(row["filed"]), "sec_accession": row["accession"], "read_on": str(today), "became": became})
            if i % 50 == 0:
                say(f"update: {i} of {len(todo)} filings")
    if len(out.waiting) == len(todo) >= SILENT:
        raise NoAnswer(f"none of the {len(todo)} filings came down. The first: {out.waiting[0]}. {LAPTOP}")
    touched |= close(store, touched)
    h = live.history(store)
    add_starts(store, h)
    trim(store)
    made = live.add_forecasts(store, live.forecast(store, h, today)) if touched else []
    out.forecasts = len(made)
    publish(store, h, data, registry, move_site(store, data, touched | {r["deal"] for r in made}), today, new_deals)
    store.save()
    say(f"update: {some(out.read, 'filing')} read, {some(out.forecasts, 'new forecast')}, {len(out.trouble)} left out, {len(out.waiting)} to try again")
    for line in (*out.trouble, *out.waiting):
        say(f"  {line}")
    return out


def some(n: int, thing: str) -> str:
    return f"{fmt_int(n)} {thing}{'' if n == 1 else 's'}"


def today() -> dt.date:
    return dt.date.today()


def command(push: bool = False, again: bool = False, say=print) -> Outcome:
    """What `python -m alf update` does: read, rebuild and check the site, and with `push` commit and send it."""
    from . import results, sitebuild
    if push:
        repo.ready(config.ROOT)
    day = today()
    out = run(Client(), day, again=again, say=say)
    results.load_all().write_markdown()
    sitebuild.build(log=say)
    if push:
        sent = repo.push(config.ROOT, f"Weekly update, {overview.in_words(day)}: {some(out.read, 'filing')}, {some(out.forecasts, 'new forecast')}")
        say("update: pushed" if sent else "update: nothing new to push")
    if os.environ.get("GITHUB_OUTPUT"):                       # the weekly job's last step reads this
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"fine={str(out.fine).lower()}\n")
    return out
