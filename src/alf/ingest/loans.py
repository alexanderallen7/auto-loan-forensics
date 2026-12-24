"""A deal's monthly loan files, turned into one history per loan.

For each deal this writes three tables: `loans` (one row per loan: facts at the sale, and how the loan
ended), `loan_months` (one row per loan and month while anything was happening) and `loan_files` (one
row per file read, with its SHA-256 and totals). No raw file touches the disk.

Month 1 is the first month whose collections belong to the trust. The state at the end of the month
before it is month 0, the cutoff.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Iterator

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from ..sec import zipread
from ..sec.client import Client, NotFound
from . import absee
from . import index as ix

LOANS, MONTHS, FILES = config.LAKE / "loans", config.LAKE / "loan_months", config.LAKE / "loan_files"
M = np.iinfo(np.int32).min                         # a missing number, once a file has been read

FLOWS = ("interest", "principal", "other", "adjustment", "chargeoff", "recovery", "repo_proceeds", "repurchase")
KEPT = ("begin_balance", "end_balance", *FLOWS, "days_late", "zero_code", "next_payment", "servicing_fee",
        "repossessed", "modified", "extended", "months_left", "current_rate")
BY_COLUMN = {column: name for name, (column, _) in absee.FIELDS.items()}
MONTH_FIELDS = tuple(BY_COLUMN[c] for c in ("period_begin", "period_end", *KEPT))
FACTS = tuple(c for c, _ in absee.STATIC.values())

# How a loan ended.
OPEN, CHARGED_OFF, PAID_OFF, REMOVED, UNEXPLAINED = 0, 1, 2, 3, 4
ENDINGS = {OPEN: "open at the last report", CHARGED_OFF: "charged off", PAID_OFF: "paid off",
           REMOVED: "repurchased, sold or moved", UNEXPLAINED: "left the file with no explanation"}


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

    @property
    def period(self) -> int:
        """The month the file reports on, as year * 12 + month - 1."""
        ends = self.batch.columns["period_end"]
        ends = ends[ends != M]
        if not len(ends):
            return M
        values, counts = np.unique(ends, return_counts=True)
        day = int(values[counts.argmax()])
        return day // 10000 * 12 + day // 100 % 100 - 1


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


def fetch(client: Client, row: dict, facts: bool) -> list[File]:
    """Read one filing's loan data. `facts` asks for the fields that never change as well."""
    fields = None if facts else (absee.KEY, *MONTH_FIELDS)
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
            raise RuntimeError(f"no loan file in {row['accession']}") from err
        name = max(xml, key=lambda i: int(i["size"] or 0))["name"]
        body = client.get(folder + name).content
        step = 1 << 25
        batch = _small(absee.read((body[i:i + step] for i in range(0, len(body), step)), fields))
        return [File(name=name, zip_bytes=0, fetched_bytes=len(body), xml_bytes=len(body), how="xml",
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


def build(pool: np.ndarray, files: list[File]) -> tuple[History, dict]:
    """Line the monthly files up by loan. `pool` holds the sorted keys of the deal's loans."""
    n, start = len(pool), files[0].period
    months = [f.period - start + 1 for f in files]
    t = months[-1]
    present = np.zeros((n, t), bool)
    values = {c: np.zeros((n, t), np.int32) for c in KEPT}
    notes = {"added_later": 0, "repeated_loans": 0}
    for f, month in zip(files, months):
        c = f.batch.columns
        at, found = _match(pool, c["key"])
        if len(np.unique(c["key"])) != len(c["key"]):
            notes["repeated_loans"] += len(c["key"]) - len(np.unique(c["key"]))
        notes["added_later"] = max(notes["added_later"], int((~found).sum()))
        rows = at[found]
        present[rows, month - 1] = True
        for name in KEPT:
            got = c[name][found]
            if name in ("days_late", "zero_code", "repossessed", "modified", "extended", "months_left"):
                got = np.clip(np.where(got == M, 0 if name != "days_late" else -1, got), -1, 32767).astype(np.int32)
            else:
                got = _cents(got)
            values[name][rows, month - 1] = got
    return History(pool, months, present, values), notes


def endings(h: History, opening: np.ndarray, truth: str = "") -> dict[str, np.ndarray]:
    """How and when each loan ended (docs/plan.md, section 5)."""
    v, p = h.values, h.present
    n, t = p.shape
    first = lambda mask: np.where(mask.any(axis=1), mask.argmax(axis=1), t)              # t means never
    code = lambda k: (v["zero_code"] & absee.BIT[k]) > 0
    off = first(p & ((v["chargeoff"] > 0) | code(4)))
    removed = first(p & (code(2) | code(3) | code(5)))
    zero = first(p & ((v["end_balance"] <= 0) | code(1)))
    last = t - 1 - p[:, ::-1].argmax(axis=1)
    seen = p.any(axis=1)
    how, when = np.full(n, OPEN, np.int8), np.full(n, t, np.int32)
    rows = np.arange(n)

    is_off = off < t
    how[is_off], when[is_off] = CHARGED_OFF, off[is_off]
    is_removed = ~is_off & (removed < t)
    how[is_removed], when[is_removed] = REMOVED, removed[is_removed]
    is_paid = ~is_off & ~is_removed & (zero < t)
    how[is_paid], when[is_paid] = PAID_OFF, zero[is_paid]

    left = ~is_off & ~is_removed & ~is_paid & (last < t - 1) & seen                       # the file goes on without it
    balance, late, due = (v[k][rows, last] for k in ("end_balance", "days_late", "next_payment"))
    could_clear = left & (late < 60) & (due >= balance)
    how[could_clear], when[could_clear] = PAID_OFF, np.minimum(last + 1, t - 1)[could_clear]
    lost = left & ~could_clear
    how[lost], when[lost] = UNEXPLAINED, last[lost]
    never = ~seen                                                                          # gone before month 1 ended
    how[never], when[never] = np.where(opening[never] > 0, UNEXPLAINED, PAID_OFF), 0
    still = how == OPEN
    when[still] = t - 1
    return {"ending": how, "end_month": when + 1, "last_month": np.where(seen, last + 1, 0).astype(np.int32)}


def _table(h: History, end: dict[str, np.ndarray]) -> pa.Table:
    """The rows of loan_months: a loan stays while it has a balance, or money still moves."""
    v = h.values
    moving = np.zeros(h.present.shape, bool)
    for k in FLOWS:
        moving |= v[k] != 0
    month = np.arange(1, h.present.shape[1] + 1)
    keep = h.present & ((v["end_balance"] > 0) | moving | (month[None, :] == end["end_month"][:, None]))
    loan, at = np.nonzero(keep)
    pick = lambda name, kind: pa.array(v[name][loan, at].astype(kind))
    flags = (v["repossessed"][loan, at] > 0) * 1 + (v["modified"][loan, at] > 0) * 2 + (v["extended"][loan, at] > 0) * 4
    columns = {"loan": pa.array(loan.astype(np.int32)), "month": pa.array((at + 1).astype(np.int16)),
               "balance": pick("end_balance", np.int32)}
    columns.update({k: pick(k, np.int32) for k in FLOWS})
    columns.update({"days_late": pick("days_late", np.int16), "zero_code": pick("zero_code", np.int16),
                    "flags": pa.array(flags.astype(np.int8))})
    return pa.table(columns)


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


def choose_pool(launch: list[File], first: File) -> tuple[np.ndarray, File | None]:
    """The deal's loans, and the launch file that describes them.

    Some deals file a preliminary, larger pool on the launch day. The first monthly file holds the
    real one. A launch file is used when it holds every loan of the first monthly file and at most 3%
    more: those extra loans paid off before the first month was reported.
    """
    month = np.unique(first.batch.columns["key"])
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


def assemble(deal: str, sale: dt.date, files: list[File]) -> tuple[pa.Table, pa.Table, pa.Table, dict]:
    """The three tables of one deal, from every loan file it made."""
    launch = _joined([f for f in files if f.filed <= sale])
    later: dict[int, File] = {}
    for f in _joined([f for f in files if f.filed > sale]):
        if f.period in later:                                 # filed again: the last version counts
            later[f.period].role = "replaced"
        later[f.period] = f
    if not later:
        raise RuntimeError("no monthly loan file yet")
    monthly = [later[k] for k in sorted(later)]
    pool, described = choose_pool(launch, monthly[0])
    for f in launch:
        f.role = "launch, used" if f is described else "launch, not used"
    for f in monthly:
        f.role = "month"
    h, notes = build(pool, monthly)
    first, begin = monthly[0].batch.columns, h.values["begin_balance"][:, 0]
    source = described or monthly[0]
    at, found = _match(np.sort(source.batch.columns["key"]), pool)
    order = np.argsort(source.batch.columns["key"], kind="stable")[at]
    if not found.all():
        raise RuntimeError(f"{int((~found).sum())} loans have no facts")
    launch_end = _cents(source.batch.columns["end_balance"])[order] if described else begin
    opening = np.where(h.present[:, 0], begin, launch_end)
    end = endings(h, opening)
    late0 = source.batch.columns["days_late"][order] if described else np.zeros(len(pool), np.int64)
    left0 = source.batch.columns["months_left"][order]
    fee = h.values["servicing_fee"]
    has_fee = fee > 0
    loans = {"loan": pa.array(np.arange(len(pool), dtype=np.int32)), **_facts(source, order),
             "opening_balance": pa.array(opening.astype(np.int64)),
             "days_late_0": pa.array(np.where(late0 == M, 0, late0).astype(np.int64)),
             "months_left_0": pa.array(np.where(left0 == M, 0, left0), pa.int64(), mask=left0 == M),
             "servicing_fee": pa.array(np.where(has_fee.any(1), fee[np.arange(len(pool)), has_fee.argmax(1)], 0).astype(np.int64)),
             **{k: pa.array(x.astype(np.int16)) for k, x in end.items()}}
    for k in FLOWS:
        loans[f"total_{k}"] = pa.array(h.values[k].sum(axis=1, dtype=np.int64))
    rows = np.arange(len(pool))
    last = np.maximum(end["last_month"] - 1, 0)
    loans["last_balance"] = pa.array(h.values["end_balance"][rows, last].astype(np.int64))
    loans["last_days_late"] = pa.array(h.values["days_late"][rows, last].astype(np.int64))
    for name, day in (("late_60", 60), ("late_30", 30)):
        hit = h.present & (h.values["days_late"] >= day) & (h.values["end_balance"] > 0)
        loans[f"first_{name}"] = pa.array(np.where(hit.any(1), hit.argmax(1) + 1, 0).astype(np.int16))
    gaps = sorted(set(range(1, h.months[-1] + 1)) - set(h.months))
    # The balance a month opens with should be the balance the last one closed with.
    if h.present.shape[1] > 1:
        both = h.present[:, 1:] & h.present[:, :-1]
        moved = both & (np.abs(h.values["begin_balance"][:, 1:].astype(np.int64) - h.values["end_balance"][:, :-1]) > 100)
        notes["balance_jumps"] = float(moved.sum() / max(1, both.sum()))
    notes.update(deal=deal, sale=sale.isoformat(), first_period=monthly[0].period, months=h.months[-1], missing_months=gaps,
                 loans=len(pool), launch_used=bool(described), opening_balance=int(opening.sum(dtype=np.int64)),
                 never_reported=int((~h.present.any(1)).sum()))
    months = _table(h, end)
    listing = []
    for f in sorted(files, key=lambda f: (f.filed, f.accession)):
        c = f.batch.columns
        listing.append({"deal": deal, "accession": f.accession, "form": f.form, "filed": f.filed, "name": f.name, "how": f.how,
                        "role": f.role, "period": f.period if f.period != M else None, "zip_bytes": f.zip_bytes,
                        "fetched_bytes": f.fetched_bytes, "xml_bytes": f.xml_bytes, "sha256": f.sha256,
                        "unread": json.dumps(f.batch.unread), "repeated": json.dumps(f.batch.repeated), "note": f.note, **_totals(c)})
    return pa.table(loans), months, pa.Table.from_pylist(listing), notes


def load_deal(deal: str, filings: list[dict], client: Client | None = None, threads: int = 3) -> dict:
    """Read every loan file of a deal and write its tables. The list of files is written last, so a
    deal that has one is complete."""
    client = client or Client()
    sale = sale_date(filings)
    todo = sorted((r for r in filings if r["form"] in ix.LOAN_FORMS), key=lambda r: (r["filed"], r["accession"]))
    after = [r for r in todo if r["filed"] > sale]
    with_facts = {r["accession"] for r in todo if r["filed"] <= sale} | {r["accession"] for r in after[:3]}
    with ThreadPoolExecutor(threads) as pool:
        files = [f for got in pool.map(lambda r: fetch(client, r, r["accession"] in with_facts), todo) for f in got]
    loans, months, listing, notes = assemble(deal, sale, files)
    listing = listing.replace_schema_metadata({"notes": json.dumps(notes)})
    for folder, table, level in ((MONTHS, months, 6), (LOANS, loans, 6), (FILES, listing, 3)):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{deal}.parquet"
        part = path.with_suffix(".part")
        delta = {"loan": "DELTA_BINARY_PACKED", "month": "DELTA_BINARY_PACKED"} if folder is MONTHS else None
        pq.write_table(table, part, compression="zstd", compression_level=level, row_group_size=4_000_000,
                       **({"column_encoding": delta, "use_dictionary": ["zero_code", "flags", "days_late", "other", "adjustment",
                                                                        "repurchase", "chargeoff", "recovery", "repo_proceeds"]} if delta else {}))
        part.replace(path)
    notes.update(files=len(files), rows=months.num_rows, fetched=sum(f.fetched_bytes for f in files), xml=sum(f.xml_bytes for f in files))
    return notes
