"""A deal's monthly loan files, lined up by loan and stored as the lender filed them.

For each deal this writes `raw_loans` (one row per loan: the facts that never change), `raw_months` (one
row per loan and month while anything was happening) and `loan_files` (one row per file read, with its
SHA-256 and totals). No raw file touches the disk. What the numbers mean differs from lender to lender,
and that is settled afterwards, in rules.py, so that a rule can change without a new download.

Month 1 is the first month whose collections belong to the trust. The state at the end of the month
before it is month 0, the cutoff.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Iterator

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from ..sec import zipread
from ..sec.client import Client, NotFound
from . import absee
from . import index as ix

RAW_LOANS, RAW_MONTHS, FILES = config.LAKE / "raw_loans", config.LAKE / "raw_months", config.LAKE / "loan_files"
M = np.iinfo(np.int32).min                         # a missing number, once a file has been read
VERSION = 6                                        # raised when this file changes what it stores, so deals load again
MOST = 0.75                                        # the part of a pool a file has to list to describe its loans
AMENDED = 14                                       # days a lender has to file again what it left out
GROWN = 0.02                                       # a second month this much longer than the first shows the real pool

FLOWS = ("interest", "principal", "other", "adjustment", "chargeoff", "recovery", "repo_proceeds", "repurchase")
STATE = ("days_late", "zero_code", "repossessed", "modified", "extended")
KEPT = ("begin_balance", "end_balance", *FLOWS, *STATE, "next_payment", "servicing_fee", "months_left", "current_rate")
BY_COLUMN = {column: name for name, (column, _) in absee.FIELDS.items()}
MONTH_FIELDS = tuple(BY_COLUMN[c] for c in ("period_begin", "period_end", *KEPT))
FACTS = tuple(c for c, _ in absee.STATIC.values())


@dataclass
class File:
    """One loan file as read: its columns, and where it came from."""
    accession: str
    form: str
    filed: dt.date
    name: str
    zip_bytes: int
    fetched_bytes: int
    xml_bytes: int
    sha256: str
    batch: absee.Batch
    how: str = "zip"
    role: str = ""
    note: str = ""
    totals: dict = field(default_factory=dict)

    def _most(self, name: str) -> int:
        got = self.batch.columns[name]
        got = got[got != M]
        if not len(got):
            return M
        values, counts = np.unique(got, return_counts=True)
        return int(values[counts.argmax()])

    @property
    def period(self) -> int:
        """The month the file reports on, as year * 12 + month - 1."""
        day = self._most("period_end")
        return M if day == M else day // 10000 * 12 + day // 100 % 100 - 1

    def total(self, name: str) -> int:
        return int(_cents(self.batch.columns[name]).sum(dtype=np.int64))

    def covers_after(self, cutoff: dt.date) -> bool:
        """Whether this is a month of the deal: it ends after the cutoff, and a file that holds the
        cutoff itself counts when most of its month came after."""
        ends, begins = self._most("period_end"), self._most("period_begin")
        if ends == M:
            return False
        first = _day(begins) if begins != M else _day(ends).replace(day=1)
        return _day(ends) > cutoff and (cutoff - first).days < 15


def _day(number: int) -> dt.date:
    """20220131 as a date. A day past the end of its month is read as the last one."""
    year, month, day = number // 10000, number // 100 % 100, number % 100
    last = (dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(year, month, min(day, last))


def _hashed(pieces: Iterator[bytes], digest) -> Iterator[bytes]:
    for piece in pieces:
        digest.update(piece)
        yield piece


def _small(batch: absee.Batch) -> absee.Batch:
    """The same numbers in half the memory. An amount that does not fit is unreadable, not a loan."""
    for name, values in batch.columns.items():
        if name == "key" or isinstance(values, pa.Array):
            continue
        missing = values == absee.MISSING
        wild = ~missing & (np.abs(values) >= 2**31 - 1)
        if wild.any():
            batch.unread[BY_COLUMN[name]] = batch.unread.get(BY_COLUMN[name], 0) + int(wild.sum())
        batch.columns[name] = np.where(missing | wild, M, values).astype(np.int32)
    return batch


class NoLoanFile(RuntimeError):
    """A filing that was made without its loan file."""


def corrected_soon(row: dict, filings: list[dict]) -> bool:
    """Whether an amendment followed a filing within two weeks."""
    return any(x["form"].endswith("/A") and 0 <= (x["filed"] - row["filed"]).days <= AMENDED for x in filings)


def other_filers(client: Client, row: dict) -> list[int]:
    """The other companies a filing was made for, read from its index page."""
    page = client.get(ix.zip_path(row["cik"], row["accession"]).replace(".zip", "-index.htm")).text
    return [cik for cik in dict.fromkeys(int(n) for n in re.findall(r"CIK=(\d{1,10})", page)) if cik != row["cik"]]


def fetch(client: Client, row: dict, facts: bool | tuple[str, ...]) -> list[File]:
    """Read one filing's loan data. `facts` asks for the fields that never change as well, or names the ones to read. A filing made
    for two companies, the trust and the lender's own, is now and then served under only one of them."""
    try:
        return _fetch(client, row, facts)
    except NotFound:
        for cik in other_filers(client, row):
            try:
                return _fetch(client, {**row, "cik": cik}, facts)
            except NotFound:
                continue
        raise


def _fetch(client: Client, row: dict, facts: bool | tuple[str, ...]) -> list[File]:
    fields = None if facts is True else (absee.KEY, *(facts or ()), *MONTH_FIELDS)
    base = dict(accession=row["accession"], form=row["form"], filed=row["filed"])
    try:
        found, total = zipread.fetch_loans(client, ix.zip_path(row["cik"], row["accession"]))
        out = []
        for entry, raw in found:
            digest = hashlib.sha256()
            batch = _small(absee.read(_hashed(zipread.unpack(raw, entry), digest), fields))
            out.append(File(name=entry.name, zip_bytes=total, fetched_bytes=len(raw), xml_bytes=entry.size,
                            sha256=digest.hexdigest(), batch=batch, **base))
        return [f for f in out if f.batch.rows] or out[:1]
    except (zipread.BadZip, NotFound, RuntimeError) as err:
        folder = f"edgar/data/{row['cik']}/{row['accession'].replace('-', '')}/"
        items = client.get(folder + "index.json").json()["directory"]["item"]
        xml = [i for i in items if i["name"].lower().endswith(".xml")]
        if not xml:
            raise NoLoanFile(f"no loan file in {row['accession']}") from err
        name, how = max(xml, key=lambda i: int(i["size"] or 0))["name"], "xml"
        try:
            body = client.get(folder + name).content
        except NotFound:                                      # listed and not served: the whole filing as one text file holds it too
            name, how = f"{row['accession']}.txt", "text"
            body = client.get(folder + name, timeout=600).content
        step = 1 << 25
        batch = _small(absee.read((body[i:i + step] for i in range(0, len(body), step)), fields))
        return [File(name=name, zip_bytes=0, fetched_bytes=len(body), xml_bytes=len(body), how=how,
                     sha256=hashlib.sha256(body).hexdigest(), batch=batch, note=str(err)[:120], **base)]


def sale_date(filings: list[dict]) -> dt.date:
    """The day of the final prospectus, or the day before the first monthly report if it was filed
    before the index starts."""
    final = [r["filed"] for r in filings if r["form"].startswith("424B")]
    if final:
        return min(final)
    first = [r["filed"] for r in filings if r["form"].startswith("10-D")]
    if first:
        return min(first) - dt.timedelta(days=1)
    return min(r["filed"] for r in filings)


def _cents(values: np.ndarray) -> np.ndarray:
    return np.where(values == M, 0, values).astype(np.int32)


def _totals(c: dict) -> dict:
    """Sums for the whole file, to compare with the lender's own report."""
    end, late = _cents(c["end_balance"]), c["days_late"]
    open_ = end > 0
    out = {"loans": len(end), "open_loans": int(open_.sum()), "begin_balance": int(_cents(c["begin_balance"]).sum(dtype=np.int64)),
           "end_balance": int(end.sum(dtype=np.int64))}
    out.update({k: int(_cents(c[k]).sum(dtype=np.int64)) for k in FLOWS})
    for days in (30, 60, 90):
        at = open_ & (late >= days)
        out[f"late_{days}_loans"], out[f"late_{days}_balance"] = int(at.sum()), int(end[at].sum(dtype=np.int64))
    return out


@dataclass
class History:
    """A deal's loans by months, each array shaped (loans, months). Column 0 is month 1."""
    keys: np.ndarray
    months: list[int]
    present: np.ndarray
    values: dict[str, np.ndarray]


def _match(keys: np.ndarray, wanted: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each wanted key, its position in the sorted `keys` and whether it is there."""
    at = np.searchsorted(keys, wanted)
    at = np.minimum(at, len(keys) - 1)
    return at, keys[at] == wanted


# The month a loan is due to end is not one of these: it moves when the lender gives a borrower more time.
SAME_LOAN = ("amount", "made_month", "term", "vehicle_value", "model_year", "score")


def fingerprint(columns: dict) -> np.ndarray:
    """One number per loan from facts that never change, to know a loan again under another number."""
    out = np.full(len(columns["key"]), 1469598103934665603, np.uint64)
    with np.errstate(over="ignore"):
        for name in SAME_LOAN:
            out = (out ^ columns[name].astype(np.int64).astype(np.uint64)) * np.uint64(1099511628211)
            out ^= out >> np.uint64(29)
    return out


def _only_once(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The values that appear exactly once, sorted, and where each one is."""
    kept, at, times = np.unique(values, return_index=True, return_counts=True)
    return kept[times == 1], at[times == 1]


def apart(f: File) -> int:
    """Where one number stands for two different loans in a file, give each its own key, made from the
    number and the loan's facts. Returns how many rows that changed."""
    c = f.batch.columns
    if "amount" not in c or not f.batch.rows:
        return 0
    order = np.argsort(c["key"], kind="stable")
    keys = c["key"][order]
    twice = np.zeros(len(keys), bool)
    twice[1:] = keys[1:] == keys[:-1]
    twice[:-1] |= twice[1:]
    rows = order[twice]
    if not len(rows):
        return 0
    prints = fingerprint({k: c[k][rows] for k in ("key", *SAME_LOAN)})
    number, at = np.unique(c["key"][rows], return_inverse=True)
    low, high = np.full(len(number), np.iinfo(np.uint64).max), np.zeros(len(number), np.uint64)
    np.minimum.at(low, at, prints), np.maximum.at(high, at, prints)
    different = (low != high)[at]
    c["key"] = c["key"].copy()
    c["key"][rows[different]] ^= prints[different]
    return int(different.sum())


def renumbered(prints: np.ndarray, balance: np.ndarray, columns: dict, new: np.ndarray, taken: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Match rows `new` of a file to loans of the pool by their facts. Loans that share every fact are
    told apart by the balance they carry over from the month before. `taken` marks the loans the file
    already shows under a number that is known. Returns (rows, loans)."""
    theirs = fingerprint(columns)
    rows, loans = [], []
    open_ = np.flatnonzero(~taken)
    for ours, other in ((prints, theirs), (prints ^ _spread(balance), theirs ^ _spread(_cents(columns["begin_balance"])))):
        left = np.setdiff1d(new, np.concatenate(rows)) if rows else new
        free = np.setdiff1d(open_, np.concatenate(loans)) if loans else open_
        a, a_at = _only_once(ours[free])
        b, b_at = _only_once(other[left])
        both, i, j = np.intersect1d(a, b, assume_unique=True, return_indices=True)
        loans.append(free[a_at[i]])
        rows.append(left[b_at[j]])
    return np.concatenate(rows), np.concatenate(loans)


def _spread(cents: np.ndarray) -> np.ndarray:
    with np.errstate(over="ignore"):
        return cents.astype(np.int64).astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15)


def build(pool: np.ndarray, files: list[File], prints: np.ndarray | None = None) -> tuple[History, dict]:
    """Line the monthly files up by loan. `pool` holds the sorted keys of the deal's loans, and `prints`
    their fingerprints in the same order."""
    n, start = len(pool), files[0].period
    months = [f.period - start + 1 for f in files]
    t = months[-1]
    present = np.zeros((n, t), bool)
    values = {c: np.zeros((n, t), np.int32) for c in KEPT}
    notes = {"added_later": 0, "repeated_loans": 0}
    names, whose = pool, np.arange(n)                          # every number a loan has gone by
    last = np.zeros(n, np.int32)
    for f, month in zip(files, months):
        c = f.batch.columns
        at, found = _match(names, c["key"])
        if not found.all() and "amount" in c and prints is not None:
            taken = np.zeros(n, bool)
            taken[whose[at[found]]] = True
            new, loan = renumbered(prints, last, c, np.flatnonzero(~found), taken)
            names, whose = np.concatenate([names, c["key"][new]]), np.concatenate([whose, loan])
            order = np.argsort(names, kind="stable")
            names, whose = names[order], whose[order]
            notes.setdefault("renumbered", []).append({"month": month, "loans": len(new), "not_matched": int((~found).sum() - len(new))})
            at, found = _match(names, c["key"])
        at = whose[at]
        if len(np.unique(c["key"])) != len(c["key"]):
            notes["repeated_loans"] += len(c["key"]) - len(np.unique(c["key"]))
        notes["added_later"] = max(notes["added_later"], int((~found).sum()))
        rows = at[found]
        present[rows, month - 1] = True
        for name in KEPT:
            got = c[name][found]
            if name in STATE or name == "months_left":
                got = np.clip(np.where(got == M, 0 if name != "days_late" else -1, got), -1, 32767).astype(np.int32)
            else:
                got = _cents(got)
            values[name][rows, month - 1] = got
        last[rows] = values["end_balance"][rows, month - 1]
    return History(pool, months, present, values), notes


def _facts(f: File, order: np.ndarray) -> dict:
    """The fields that never change, for some rows of a file."""
    out = {}
    for name in FACTS:
        c = f.batch.columns[name]
        if isinstance(c, pa.Array):
            out[name] = c.take(pa.array(order)).dictionary_encode()
        else:
            got = c[order]
            out[name] = pa.array(np.where(got == M, 0, got), pa.int64(), mask=got == M)
    out["asset"] = f.batch.columns["asset"].take(pa.array(order))
    return out


def same_numbers(launch: list[File], first: File) -> int:
    """Nissan 2025-B numbers its loans one way on the launch day and another way in every month after it. The
    loans of such a launch file get their monthly numbers by their facts. Returns how many files that took."""
    done = 0
    keys = np.unique(first.batch.columns["key"])
    for f in launch:
        c = f.batch.columns
        if "amount" not in c or "amount" not in first.batch.columns or np.isin(keys, c["key"], assume_unique=False).mean() > 0.01:
            continue
        month = first.batch.columns
        rows, loans = renumbered(fingerprint(c), _cents(c["end_balance"]), month, np.arange(first.batch.rows), np.zeros(f.batch.rows, bool))
        if len(rows) > MOST * min(first.batch.rows, f.batch.rows):
            c["key"] = c["key"].copy()
            c["key"][loans] = month["key"][rows]
            a, b = np.setdiff1d(np.arange(f.batch.rows), loans), np.setdiff1d(np.arange(first.batch.rows), rows)
            if len(a) == len(b):                                # the few with a fact that was corrected, in order of amount
                c["key"][a[np.argsort(c["amount"][a], kind="stable")]] = month["key"][b[np.argsort(month["amount"][b], kind="stable")]]
            done += 1
    return done


def choose_pool(launch: list[File], first: File, second: File | None = None) -> tuple[np.ndarray, File | None]:
    """The deal's loans, and the launch file that shows all of them at the cutoff.

    Some deals file a preliminary pool on the launch day, larger or smaller. The first monthly file holds
    the real one. A launch file is the pool when it holds every loan of the first monthly file and at most
    3% more: those extra loans paid off before the first month was reported.

    A pool is closed once it is sold, so it can't grow. When the second month lists many more loans than the
    first, and a launch file lists them too, the lender filed its first month on the smaller of two pools it
    had ready, and the second month counts.
    """
    month = np.unique(first.batch.columns["key"])
    if second is not None and second.batch.rows > (1 + GROWN) * first.batch.rows:
        later = np.unique(second.batch.columns["key"])
        if any(np.isin(later, f.batch.columns["key"]).mean() > 0.999 for f in launch):
            month = np.union1d(month, later)
    best, extra = None, None
    for f in launch:
        keys = np.unique(f.batch.columns["key"])
        inside = np.isin(month, keys, assume_unique=True).mean()
        more = len(keys) / len(month) - 1
        if inside > 0.999 and more <= 0.03 and (extra is None or more <= extra):
            best, extra = f, more
    if best is None:
        return month, None
    return np.unique(np.concatenate([month, np.unique(best.batch.columns["key"])])), best


def known_at_sale(pool: np.ndarray, files: list[File]) -> File | None:
    """Which of some files, all public at the sale, lists the most of the pool, and the last of them if
    several do. None when that is not most of the pool."""
    shown = [(np.isin(pool, f.batch.columns["key"]).mean(), f.filed, i) for i, f in enumerate(files)]
    return files[max(shown)[-1]] if shown and max(shown)[0] >= MOST else None


def _state(f: File | None, pool: np.ndarray, name: str) -> np.ndarray:
    """One column of a file for every loan of the pool, missing where the file does not list the loan."""
    if f is None:
        return np.full(len(pool), M, np.int32)
    order = np.argsort(f.batch.columns["key"], kind="stable")
    at, found = _match(f.batch.columns["key"][order], pool)
    return np.where(found, f.batch.columns[name][order[at]], M)


def _joined(files: list[File]) -> list[File]:
    """Files in the order they were filed, with the parts of a split file put together."""
    out: list[File] = []
    for f in sorted(files, key=lambda f: (f.filed, f.accession)):
        same = out and out[-1].accession == f.accession and out[-1].period == f.period
        if same and not np.isin(f.batch.columns["key"], out[-1].batch.columns["key"]).any():
            a, b = out[-1].batch, f.batch
            columns = {k: pa.concat_arrays([v, b.columns[k]]) if isinstance(v, pa.Array) else np.concatenate([v, b.columns[k]])
                       for k, v in a.columns.items()}
            out[-1].batch = absee.Batch(columns, a.rows + b.rows, {**a.unread, **b.unread}, {**a.repeated, **b.repeated})
            out[-1].note = (out[-1].note + " joined with " + f.name).strip()
            f.role = "part of the file above"
        else:
            out.append(f)
    return out


def sort_out(files: list[File], sale: dt.date, cutoff: dt.date | None, stated: float | None = None) -> tuple[list[File], list[File]]:
    """The files that show the pool before it was sold, and one file for each month of the deal.

    A deal's first months are sometimes filed before the sale, and the state at the cutoff is sometimes
    filed again after it, so the cutoff decides and not the filing date. A month filed before the sale is
    left out when the next file goes back to the cutoff and covers it again, or when it ends at the
    balance the prospectus states for the cutoff.
    """
    known = [f for f in files if f.period != M]
    if cutoff is None:
        early, late = [f for f in known if f.filed <= sale], [f for f in known if f.filed > sale]
    else:
        early = [f for f in known if f.filed <= sale or not f.covers_after(cutoff)]
        late = [f for f in known if f.filed > sale and f.covers_after(cutoff)]
    months: dict[int, File] = {}
    for f in _joined(late):
        if f.period in months:                                # filed again: the last version counts
            months[f.period].role = "replaced"
        months[f.period] = f
    launch = _joined(early)
    if cutoff is not None and months:
        for f in sorted((f for f in launch if f.covers_after(cutoff)), key=lambda f: -f.period):
            following = months[min(months)]
            goes_on = abs(following.total("begin_balance") - f.total("end_balance")) < 0.01 * f.total("end_balance")
            again = abs(following.total("begin_balance") - f.total("begin_balance")) < abs(following.total("begin_balance") - f.total("end_balance"))
            at_cutoff = bool(stated) and abs(f.total("end_balance") / 100 / stated - 1) < 0.0005
            if f.period < min(months) and goes_on and not again and not at_cutoff:
                months[f.period] = f
        launch = [f for f in launch if f is not months.get(f.period)]
    if not months:
        raise RuntimeError("no monthly loan file yet")
    return launch, [months[k] for k in sorted(months)]


def _with_rest(source: File, other: File, pool: np.ndarray) -> File:
    """A file with the pool's loans it lacks added from another one."""
    a, b = source.batch.columns, other.batch.columns
    missing = pool[~np.isin(pool, a["key"])]
    if not len(missing) or "amount" not in b:
        return source
    keys, rows = np.unique(b["key"], return_index=True)
    rows = rows[np.isin(keys, missing)]
    columns = {k: pa.concat_arrays([v, b[k].take(pa.array(rows))]) if isinstance(v, pa.Array) else np.concatenate([v, b[k][rows]]) for k, v in a.items()}
    return replace(source, batch=absee.Batch(columns, source.batch.rows + len(rows), source.batch.unread, source.batch.repeated))


def with_new_numbers(files: list[File], sale: dt.date, again) -> list[File]:
    """Read a month's file again with the facts about each loan where it holds a number the files before
    it did not use, or a number two loans share, so its loans can be matched by their facts."""
    out = {id(f): [f] for f in files}
    shared = np.empty(0, np.uint64)
    for f in files:
        before = f.batch.columns["key"]
        if apart(f):
            shared = np.union1d(shared, before[before != f.batch.columns["key"]])
    known = np.empty(0, np.uint64)
    for f in sorted((f for f in files if f.filed > sale and f.batch.rows), key=lambda f: (f.period, f.filed, f.accession)):
        keys, times = np.unique(f.batch.columns["key"], return_counts=True)
        if len(known) and "amount" not in f.batch.columns and (not np.isin(keys, known).all() or np.isin(keys[times > 1], shared).any()):
            out[id(f)] = again(f)
            for g in out[id(f)]:
                apart(g)
            keys = np.unique(np.concatenate([g.batch.columns["key"] for g in out[id(f)]]))
        known = np.union1d(known, keys)
    return [g for f in files for g in out[id(f)]]


def line_up(deal: str, sale: dt.date, files: list[File], cutoff: dt.date | None = None, stated: float | None = None) -> tuple[History, dict, list[dict], dict]:
    """Every loan of the deal by month, as filed, from all of its files. Returns the history, the facts
    about each loan, a row for each file, and notes."""
    launch, monthly = sort_out(files, sale, cutoff, stated)
    other_numbers = same_numbers(launch, monthly[0])
    pool, whole = choose_pool(launch, monthly[0], monthly[1] if len(monthly) > 1 else None)
    known = known_at_sale(pool, [f for f in launch if f.filed <= sale])
    lists = lambda f: np.isin(pool, f.batch.columns["key"]).mean() if f else 0.0
    if (first := known_at_sale(pool, [f for f in monthly[:1] if f.filed <= sale])) and lists(first) > lists(known) + GROWN:
        known = first                                          # the only one, or the larger of two pools filed before the sale
    for f in launch:
        f.role = "launch, used" if f is whole or f is known else "launch, not used"
    for f in monthly:
        f.role = "month"
    # The facts about a loan come from the file that was public at the sale. A loan added later has them from
    # the file that shows the final pool, or from the first month.
    parts = [f for f in (known, whole, monthly[0]) if f is not None and "amount" in f.batch.columns]
    if not parts:
        raise RuntimeError("the first month was read without the facts about each loan")
    source = parts[0]
    for f in parts[1:]:
        source = _with_rest(source, f, pool)
    order = np.argsort(source.batch.columns["key"], kind="stable")
    at, found = _match(source.batch.columns["key"][order], pool)
    if not found.all():
        raise RuntimeError(f"{int((~found).sum())} loans have no facts")
    order = order[at]
    h, notes = build(pool, monthly, fingerprint(source.batch.columns)[order])
    n, t = h.present.shape
    rows = np.arange(n)
    opening = np.where(h.present[:, 0], h.values["begin_balance"][:, 0], _cents(_state(whole, pool, "end_balance")))
    seen = h.present.any(axis=1)
    last = t - 1 - h.present[:, ::-1].argmax(axis=1)
    pick = lambda name: source.batch.columns[name][order]
    number = lambda values: pa.array(np.where(values == M, 0, values).astype(np.int64), mask=values == M)
    months_known = known is monthly[0]                          # filed by the sale, but it ends a month after the cutoff
    listed = np.isin(pool, known.batch.columns["key"]) if known else np.zeros(n, bool)
    late0 = _state(whole or (None if months_known else known), pool, "days_late")
    ends, begins = _state(None if months_known else known, pool, "end_balance"), _state(known, pool, "begin_balance")
    left0, due0, fee = pick("months_left"), pick("next_payment"), h.values["servicing_fee"]
    facts = {**_facts(source, order), "opening_balance": opening.astype(np.int64), "days_late_0": np.where(late0 == M, 0, late0).astype(np.int64),
             "months_left_0": number(left0), "payment_0": number(due0),
             "servicing_fee": np.where((fee > 0).any(1), fee[rows, (fee > 0).argmax(1)], 0).astype(np.int64),
             # What was public about each loan at the sale: listed or not, its balance at the cutoff and how late it was. Where
             # the file filed by then is the first month's, that is how late it was a month after the cutoff.
             "in_launch_file": listed, "launch_balance": number(np.where(ends > 0, ends, begins)), "launch_days_late": number(_state(known, pool, "days_late")),
             "last_seen": np.where(seen, last + 1, 0).astype(np.int64), "last_due": h.values["next_payment"][rows, last].astype(np.int64)}
    # The balance a month opens with should be the balance the last one closed with.
    if t > 1:
        both = h.present[:, 1:] & h.present[:, :-1]
        moved = both & (np.abs(h.values["begin_balance"][:, 1:].astype(np.int64) - h.values["end_balance"][:, :-1]) > 100)
        notes["balance_jumps"] = float(moved.sum() / max(1, both.sum()))
    first = monthly[0]
    notes["launch_files_renumbered"] = other_numbers
    notes.update(version=VERSION, deal=deal, sale=sale.isoformat(), cutoff=cutoff and cutoff.isoformat(), first_period=first.period, months=h.months[-1],
                 months_filed=h.months, missing_months=sorted(set(range(1, h.months[-1] + 1)) - set(h.months)), loans=n, launch_used=bool(whole), known_at_sale=float(listed.mean()), known_filed=known and known.filed.isoformat(),
                 opening_balance=int(opening.sum(dtype=np.int64)), never_reported=int((~seen).sum()),
                 first_file=dict(begins=first._most("period_begin"), ends=first._most("period_end"), opened=first.total("begin_balance"), closed=first.total("end_balance")),
                 launch_file=whole and dict(begins=whole._most("period_begin"), ends=whole._most("period_end"), filed=whole.filed.isoformat(),
                                                opened=whole.total("begin_balance"), closed=whole.total("end_balance")))
    listing = []
    for f in sorted(files, key=lambda f: (f.filed, f.accession)):
        listing.append({"deal": deal, "accession": f.accession, "form": f.form, "filed": f.filed, "name": f.name, "how": f.how,
                        "role": f.role, "period": f.period if f.period != M else None, "zip_bytes": f.zip_bytes,
                        "fetched_bytes": f.fetched_bytes, "xml_bytes": f.xml_bytes, "sha256": f.sha256,
                        "unread": json.dumps(f.batch.unread), "repeated": json.dumps(f.batch.repeated), "note": f.note,
                        "begins": None if f._most("period_begin") == M else f._most("period_begin"),
                        "ends": None if f._most("period_end") == M else f._most("period_end"), **_totals(f.batch.columns)})
    return h, facts, listing, notes


def month_table(h: History, keep: np.ndarray) -> pa.Table:
    """The chosen cells of a history as one row per loan and month."""
    v = h.values
    loan, at = np.nonzero(keep)
    pick = lambda name, kind: pa.array(v[name][loan, at].astype(kind))
    flags = (v["repossessed"][loan, at] > 0) * 1 + (v["modified"][loan, at] > 0) * 2 + (v["extended"][loan, at] > 0) * 4
    columns = {"loan": pa.array(loan.astype(np.int32)), "month": pa.array((at + 1).astype(np.int16)), "balance": pick("end_balance", np.int32)}
    columns.update({k: pick(k, np.int32) for k in FLOWS})
    columns.update({"days_late": pick("days_late", np.int16), "zero_code": pick("zero_code", np.int16), "flags": pa.array(flags.astype(np.int8))})
    return pa.table(columns)


def moving(h: History) -> np.ndarray:
    """Where money of any kind moved."""
    out = np.zeros(h.present.shape, bool)
    for k in FLOWS:
        out |= h.values[k] != 0
    return out


def worth_keeping(h: History) -> np.ndarray:
    """Some lenders keep a finished loan in the file for good. Its months are stored until nothing about
    it changes any more."""
    v, p = h.values, h.present
    still = np.zeros(p.shape, bool)
    flat = (v["end_balance"] <= 0) & ~moving(h)
    same = np.ones(p[:, 1:].shape, bool)
    for k in ("zero_code", "repossessed", "modified", "extended"):
        same &= v[k][:, 1:] == v[k][:, :-1]
    still[:, 1:] = p[:, 1:] & p[:, :-1] & flat[:, 1:] & (v["end_balance"][:, :-1] <= 0) & same
    return p & ~still


def write(folder, deal: str, table: pa.Table, level: int = 6, months: bool = False) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{deal}.parquet"
    part = path.with_suffix(".part")
    how = {}
    if months:                                                # most columns are nearly all zeros
        how = {"column_encoding": {"loan": "DELTA_BINARY_PACKED", "month": "DELTA_BINARY_PACKED"},
               "use_dictionary": ["zero_code", "flags", "days_late", "other", "adjustment", "repurchase", "chargeoff", "recovery", "repo_proceeds"]}
    pq.write_table(table, part, compression="zstd", compression_level=level, row_group_size=4_000_000, **how)
    part.replace(path)


def load_deal(deal: str, filings: list[dict], client: Client | None = None, threads: int = 3, cutoff: dt.date | None = None, stated: float | None = None) -> dict:
    """Read every loan file of a deal and store it as filed. The list of files is written last, so a
    deal that has one is complete."""
    client = client or Client()
    sale = sale_date(filings)
    todo = sorted((r for r in filings if r["form"] in ix.LOAN_FORMS), key=lambda r: (r["filed"], r["accession"]))
    after = [r for r in todo if r["filed"] > sale]
    with_facts = {r["accession"] for r in todo if r["filed"] <= sale} | {r["accession"] for r in after[:3]}
    empty: list[str] = []

    def read(r: dict) -> list[File]:
        try:
            return fetch(client, r, r["accession"] in with_facts)
        except NoLoanFile:                                        # the lender left it out, and filed again a few days later
            if not corrected_soon(r, todo):
                raise
            empty.append(r["accession"])
            return []

    with ThreadPoolExecutor(threads) as pool:
        files = [f for got in pool.map(read, todo) for f in got]
    files = with_new_numbers(files, sale, lambda f: fetch(client, next(r for r in todo if r["accession"] == f.accession), True))
    h, facts, listing, notes = line_up(deal, sale, files, cutoff, stated)
    notes["filed_empty"] = empty
    months = month_table(h, worth_keeping(h))
    write(RAW_MONTHS, deal, months, months=True)
    write(RAW_LOANS, deal, pa.table(facts))
    write(FILES, deal, pa.Table.from_pylist(listing).replace_schema_metadata({"notes": json.dumps(notes)}), level=3)
    notes.update(files=len(files), rows=months.num_rows, fetched=sum(f.fetched_bytes for f in files), xml=sum(f.xml_bytes for f in files))
    return notes


def notes_of(deal: str) -> dict:
    return json.loads(pq.read_schema(FILES / f"{deal}.parquet").metadata[b"notes"])


def stored_version(deal: str) -> int:
    """The version a stored deal was read with, or 0 when it is not stored."""
    return notes_of(deal).get("version", 1) if (FILES / f"{deal}.parquet").exists() else 0


def open_raw(deal: str) -> tuple[History, pa.Table, dict]:
    """A stored deal, back in the shape it had when its files were lined up."""
    facts, long, notes = pq.read_table(RAW_LOANS / f"{deal}.parquet"), pq.read_table(RAW_MONTHS / f"{deal}.parquet"), notes_of(deal)
    n, t = facts.num_rows, notes["months"]
    get = lambda name: long[name].to_numpy()
    at = (get("loan"), get("month") - 1)
    present = np.zeros((n, t), bool)
    present[at] = True
    values = {}
    for name, column in [("end_balance", "balance"), *((k, k) for k in (*FLOWS, "days_late", "zero_code"))]:
        values[name] = np.zeros((n, t), np.int32)
        values[name][at] = get(column)
    flags = get("flags")
    for name, bit in (("repossessed", 1), ("modified", 2), ("extended", 4)):
        values[name] = np.zeros((n, t), np.int32)
        values[name][at] = (flags & bit) > 0
    seen = facts["last_seen"].to_numpy()
    for m in range(1, t):                                      # the months left out by worth_keeping
        quiet = ~present[:, m] & present[:, m - 1] & (values["end_balance"][:, m - 1] <= 0) & (m < seen)
        present[quiet, m] = True
        for k in ("zero_code", "repossessed", "modified", "extended"):
            values[k][quiet, m] = values[k][quiet, m - 1]
    return History(np.arange(n), notes["months_filed"], present, values), facts, notes
