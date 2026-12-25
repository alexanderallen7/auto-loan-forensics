"""One row per deal and month, from the lender's own monthly reports, and the check of the loan files
against them (docs/plan.md, section 6)."""
from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass

import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from . import documents, reports
from . import rules as R

DEAL_MONTHS = config.LAKE / "deal_months"
SCHEMA = pa.schema([("deal", pa.string()), ("period", pa.int32()), ("period_start", pa.date32()), ("period_end", pa.date32()),
                    ("accession", pa.string()), ("form", pa.string()), ("filed", pa.date32()), ("accepted", pa.timestamp("ms")),
                    ("cik", pa.int64()), ("times_filed", pa.int16()),
                    *[(name, pa.float64()) for name in (*reports.FIELDS, *reports.MONEY_IN)], ("servicing_fee", pa.float64()), ("cum_basis", pa.string())])


# The loan files of these lenders leave out what repossessed cars sold for, so their net loss cannot be
# worked out from the files. Their recoveries come from the monthly reports.
NO_SALE_PROCEEDS = {"mercedes-benz"}
# Carvana's loan files show recoveries before the cost of collecting them, which its reports print on a line
# of their own. Bridgecrest's reports print the cost too, but its loan files are already net of it.
RECOVERIES_BEFORE_COSTS = {"carvana"}


def period_of(day: dt.date) -> int:
    """A month as one number: year * 12 + month - 1."""
    return day.year * 12 + day.month - 1


def lender_of(deal: str) -> str:
    return deal.rsplit("-20", 1)[0]


def _another_deal(row: dict, known: dict[int, dict]) -> bool:
    """Ford once filed the 2017-B report under 2017-C as well. A deal's original pool never changes, so a
    report with a different one belongs to another deal."""
    mine = next((r["pool_original"] for r in known.values() if r["pool_original"]), None)
    return bool(mine and row["pool_original"] and abs(row["pool_original"] / mine - 1) > 0.02)


def _signed(row: dict) -> dict:
    """GM Financial prints a month's net loss without its sign in months when recoveries were larger."""
    own = _own_net(row)
    if own is not None and row["net_loss"] is not None and own < 0 < row["net_loss"] and abs(own + row["net_loss"]) < 0.05:
        row["net_loss"] = own
    return row


def _month_after(row: dict, known: dict[int, dict]) -> int | None:
    """CarMax 2025-2 went on printing the dates of its first month on the next two reports. A report that opens
    with the balance another one closed with, to the dollar, belongs to the month after it."""
    return next((p + 1 for p, r in known.items() if p + 1 not in known and r["pool_end"] and row["pool_start"] and abs(r["pool_end"] - row["pool_start"]) < 1), None)


def parse(deal: str, documents_table: pa.Table, known: dict[int, dict] | None = None) -> tuple[list[dict], list[str]]:
    """The rows of deal_months for one deal, oldest first, and the filings that could not be read. `known` holds
    the months that were read before, when only the newest filings are at hand."""
    lender = lender_of(deal)
    filings: dict[str, list[dict]] = {}
    for d in documents_table.to_pylist():
        filings.setdefault(d["accession"], []).append(d)
    by_period: dict[int, dict] = dict(known or {})
    unread = []
    order = sorted(filings.values(), key=lambda docs: (docs[0]["accepted"] or dt.datetime.combine(docs[0]["filed"], dt.time())))
    for docs in order:
        best = _signed(max((reports.read(lender, d["text"]) for d in docs), key=reports.found))
        first = docs[0]
        end = best["period_end"]
        # A report comes out within three months of the period it covers. A corrected one can come later,
        # for a month that has a report already.
        late = 95 if end is None or first["form"] != "10-D/A" or period_of(end) not in by_period else 800
        if reports.found(best) < 5 or end is None or not 0 <= (first["filed"] - end).days <= late:
            unread.append(f"{first['accession']} filed {first['filed']}: {reports.found(best)} numbers, period {end}")
            continue
        if _another_deal(best, by_period):
            unread.append(f"{first['accession']} filed {first['filed']}: the report of another deal")
            continue
        period = period_of(end)
        if period in by_period and first["form"] == "10-D" and (after := _month_after(best, by_period)):
            period, start = after, dt.date(after // 12, after % 12 + 1, 1)
            best |= {"period_start": start, "period_end": (start + dt.timedelta(days=31)).replace(day=1) - dt.timedelta(days=1)}
        row = {"deal": deal, "period": period, "times_filed": by_period.get(period, {}).get("times_filed", 0) + 1,
               **{k: first[k] for k in ("accession", "form", "filed", "accepted", "cik")}, **best}
        row["servicing_fee"] = next((f for d in docs if (f := reports.fee_rate(d["text"], best["pool_start"])) is not None), None)
        by_period[period] = row
    return [by_period[k] for k in sorted(by_period)], unread


def usual(rows: list[dict], name: str) -> float | None:
    """The value most of a deal's reports give for something that never changes. Drive 2018-1 printed another
    deal's loan count for a year."""
    seen = Counter(r[name] for r in rows if r[name])
    return seen.most_common(1)[0][0] if seen else None


def yearly_fee(rows: list[dict]) -> float | None:
    """The yearly servicing fee most of a deal's reports charge. A first report that covers two months charges
    for both, so it is only asked when it is the only one, and shared out over its months."""
    later = usual(rows[1:], "servicing_fee")
    if later or not rows or not rows[0]["servicing_fee"]:
        return later
    first = rows[0]
    covers = max(1, round((first["period_end"] - first["period_start"]).days / 30.4)) if first["period_start"] else 1
    return round(round(first["servicing_fee"] / covers / reports.FEE_STEP) * reports.FEE_STEP, 4)


def running_scale(told: list[float | None], ours: list[float]) -> list[float | None]:
    """Recoveries in the reports over recoveries in the loan files, both added up as far as each month. Nothing until
    both have some, or while the reports leave them out in more than one month in ten."""
    top, bottom, said, out = 0.0, 0.0, 0, []
    for n, (t, o) in enumerate(zip(told, ours, strict=True), 1):
        if t is not None and t == t:
            top, bottom, said = top + t, bottom + o, said + 1
        out.append(top / bottom if top > 0 and bottom > 0 and said >= 0.9 * n else None)
    return out


def loan_count(ours: int, rows: list[dict], in_prospectus: int | None) -> float | None:
    """The deal's own number of loans, for the check. Reports misprint it: Carvana 2022-P2 gives another count
    from its second month on. So a match with the first report, with most of them or with the prospectus will do."""
    told = [next((r["loans_original"] for r in rows if r["loans_original"]), None), usual(rows, "loans_original"), in_prospectus]
    return min((float(n) for n in told if n), key=lambda n: abs(n - ours), default=None)


def _own_net(row: dict) -> float | None:
    if row["charged_off"] is None or row["recovered"] is None:
        return None
    return row["charged_off"] + (row["other_loss"] or 0.0) - row["recovered"]


def fill(rows: list[dict]) -> list[dict]:
    """Complete the running total of net losses.

    Some lenders print only a percentage, so their total is the sum of the months. Others print zeros
    for the losses in the last report, once the deal has been called and the pool is gone. There the
    month's own charge-offs and recoveries are added to the last total.
    """
    total, whole = 0.0, True
    if rows and rows[0]["pool_end"] is None and rows[0]["pool_start"] is not None:
        # World Omni's first report prints one balance, and it is the closing one.
        rows[0]["pool_start"], rows[0]["pool_end"] = rows[0]["pool_original"], rows[0]["pool_start"]
    for i, row in enumerate(rows):
        before = rows[i - 1] if i else None
        blanked = bool(before and before["cum_net_loss"] and not row["cum_net_loss"] and not row["pool_end"]
                       and abs(before["cum_net_loss"]) > 1000)
        if blanked:
            row["net_loss"], row["cum_net_loss"], row["cum_net_loss_share"] = _own_net(row), None, None
        whole &= row["net_loss"] is not None and (i == 0 or row["period"] == before["period"] + 1)
        total += row["net_loss"] or 0.0
        if row["cum_net_loss"] is not None:
            row["cum_basis"] = "reported"
            continue
        row["cum_basis"] = None
        if blanked and row["net_loss"] is not None:
            row["cum_net_loss"], row["cum_basis"] = before["cum_net_loss"] + row["net_loss"], "last total plus the month"
        elif whole:
            row["cum_net_loss"], row["cum_basis"] = total, "sum of the months"
    return rows


def build(deal: str) -> tuple[pa.Table, list[str]]:
    rows, unread = parse(deal, pq.read_table(documents.REPORTS / f"{deal}.parquet"))
    table = pa.Table.from_pylist(fill(rows), SCHEMA)
    DEAL_MONTHS.mkdir(parents=True, exist_ok=True)
    path = DEAL_MONTHS / f"{deal}.parquet"
    pq.write_table(table, path.with_suffix(".part"), compression="zstd")
    path.with_suffix(".part").replace(path)
    return table, unread


@dataclass
class Check:
    """One comparison of the loan files with the reports."""
    name: str
    ours: float | None
    theirs: float | None
    limit: float | None

    @property
    def gap(self) -> float | None:
        return None if self.ours is None or self.theirs is None else self.ours - self.theirs

    @property
    def passes(self) -> bool | None:
        return None if self.gap is None or self.limit is None else abs(self.gap) <= self.limit


GONE_EARLY = 0.005                                 # the most of a pool that may leave before its first loan file and never be listed


def gone_early(listed: int, stated: float | None, file: dict, report: dict) -> int:
    """How many loans left before the first loan file was cut and are in no file. Exeter's newer deals leave
    out loans that paid off or were bought back in the first weeks. That is what happened when the file is
    a little short and the loans still open at the end of that month are the ones the report counts."""
    short, ours, theirs = (stated or 0) - listed, file.get("open_loans"), report.get("loans_end")
    return int(short) if ours and theirs and 0 < short <= GONE_EARLY * stated and abs(ours - theirs) <= 0.0001 * theirs else 0


def _loan_totals(deal: str) -> tuple[dict[int, dict], dict]:
    return {r["period"]: r for r in pq.read_table(R.POOL / f"{deal}.parquet").to_pylist()}, R.notes_of(deal)


def came_in(files: dict[int, dict], rows: dict[int, dict]) -> dict:
    """What came in, by the loan files and by the reports, over the same months: principal, and interest where the
    reports have a line for it or else everything collected. A report covers every month since the one before it, which
    matters for a first report on two months. This is for looking and not a check a deal has to pass, because lenders
    differ on what they count here: extension fees, or a first report that starts halfway through a month."""
    kind = next((k for k in reports.CAME_IN if any(r.get(k) is not None for r in rows.values())), None)
    ours, theirs, before = 0.0, 0.0, min(files, default=0) - 1
    paid, said = 0.0, 0.0
    for p in sorted(rows):
        got, before = [files[q] for q in range(before + 1, p + 1) if q in files], p
        if kind and got and rows[p].get(kind) is not None:
            ours += sum(f["interest"] if kind == "interest" else f["interest"] + f["principal"] + f["recovery"] + f["repurchase"] for f in got) / 100
            theirs += rows[p][kind]
        if got and rows[p].get(reports.PAID_DOWN) is not None:
            paid += sum(f["principal"] for f in got) / 100
            said += rows[p][reports.PAID_DOWN]
    return {"came_in": kind, "came_in_ours": ours, "came_in_theirs": theirs, "principal_ours": paid, "principal_theirs": said}


def reconcile(deal: str, loans_in_prospectus: int | None = None, balance_in_prospectus: float | None = None) -> dict:
    """Loan count, charge-offs and net loss: the loan files against the monthly reports.

    Some prospectuses describe a larger pool, cut a month before the one that was sold. Where that is the only
    count there is, the loans still open at the end of the first month are compared with the first report."""
    files, notes = _loan_totals(deal)
    rows = {r["period"]: r for r in pq.read_table(DEAL_MONTHS / f"{deal}.parquet").to_pylist()}
    shared = sorted(set(files) & set(rows))
    pool = usual(list(rows.values()), "pool_original") or notes["opening_balance"] / 100
    count = loan_count(notes["loans"], [rows[p] for p in sorted(rows)], loans_in_prospectus)
    out = {"deal": deal, "pool": pool, "loans": notes["loans"], "months_shared": len(shared),
           "months_loans": len(files), "months_reports": len(rows), "last_shared": shared[-1] if shared else None,
           "money_missing": notes.get("money_missing"), **came_in(files, rows)}
    checks = [Check("loans", notes["loans"], count, None if count is None else 0.001 * count)]
    if shared and shared[0] == min(files) and checks[0].passes is False:
        out["loans_gone_early"] = gone_early(notes["loans"], count, files[shared[0]], rows[shared[0]])
        other_pool = count == loans_in_prospectus and bool(balance_in_prospectus) and abs(balance_in_prospectus / pool - 1) > 0.0005
        if (out["loans_gone_early"] or other_pool) and rows[shared[0]]["loans_end"]:
            checks = [Check("loans", files[shared[0]]["open_loans"], rows[shared[0]]["loans_end"], 0.001 * rows[shared[0]]["loans_end"])]
    if shared:
        last = shared[-1]
        missing = [p for p in range(shared[0], last + 1) if p not in files or p not in rows]
        out["months_missing"] = len(missing)
        ours = sum(files[p]["chargeoff"] for p in shared) / 100
        known = [rows[p]["charged_off"] for p in shared]
        theirs = sum(known) if all(k is not None for k in known) else None
        # When a loan comes back, some reports take its charge-off back and others show that on a line of
        # its own. Whichever way of counting is closer is the one compared.
        gross = sum(files[p]["written_off"] for p in shared) / 100
        net = ours - sum(files[p]["recovery"] for p in shared) / 100
        if theirs is not None and abs(gross - theirs) < abs(ours - theirs):
            ours = gross
        checks.append(Check("charge-offs", ours, theirs, None if theirs is None else max(0.01 * abs(theirs), 0.0005 * pool)))
        # The running total is compared at the last month that prints one. On Santander's deals that total is
        # after "Other Adjustments", what the lender paid for loans it had already charged off, and the loan
        # files leave the price blank. So where every month's own net loss is given, their sum is compared.
        printed = [p for p in shared if rows[p]["cum_net_loss"] is not None]
        told = rows[printed[-1]]["cum_net_loss"] if printed else None
        out["net_loss_through"] = printed[-1] if printed else None
        if printed and printed[-1] != last:
            net = sum(files[p]["chargeoff"] - files[p]["recovery"] for p in shared if p <= printed[-1]) / 100
        monthly = [rows[p]["net_loss"] for p in sorted(rows) if printed and p <= printed[-1]]
        out["other_adjustments"] = None
        if monthly and None not in monthly and len(monthly) == printed[-1] - min(rows) + 1:
            out["other_adjustments"] = round(told - sum(monthly), 2)
            told = sum(monthly)
        costs = sum(rows[p].get("recovery_costs") or 0 for p in rows if printed and p <= printed[-1]) if lender_of(deal) in RECOVERIES_BEFORE_COSTS else 0.0
        out["recovery_costs"] = round(costs, 2)
        told = None if told is None else told - costs
        limit = None if told is None or lender_of(deal) in NO_SALE_PROCEEDS else max(0.05 * abs(told), 0.001 * pool)
        checks.append(Check("net loss", net, told, limit))
        out["month_gaps"] = sum(abs(files[p]["chargeoff"] / 100 - rows[p]["charged_off"]) > 1 for p in shared if rows[p]["charged_off"] is not None)
        out["balance_gap"] = (None if rows[last]["pool_end"] is None else files[last]["end_balance"] / 100 - rows[last]["pool_end"])
        apart = {p: (files[p]["end_balance"] / 100 - rows[p]["pool_end"]) / pool for p in shared if rows[p]["pool_end"]}
        worst = max(apart, key=lambda p: abs(apart[p]), default=None)
        out["worst_balance_gap_share"], out["worst_balance_period"] = apart.get(worst), worst
    for c in checks:
        key = c.name.replace(" ", "_").replace("-", "_")
        out.update({f"{key}_ours": c.ours, f"{key}_theirs": c.theirs, f"{key}_limit": c.limit, f"{key}_pass": c.passes})
    tested = [c.passes for c in checks if c.passes is not None]
    out["passes"] = bool(tested) and all(tested)
    return out
