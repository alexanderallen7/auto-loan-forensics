"""One row per deal: what was sold and when, how it is going, and whether its files agree with its reports."""
from __future__ import annotations

import calendar
import datetime as dt
import statistics

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import config, jobs
from .groups import LTV, SCORE_OK, SQL, credit_group
from .ingest import deal_months as D
from .ingest import forecasts as F
from .ingest import index as ix
from .ingest import loans as L
from .ingest import rules as R

OUT = config.LAKE / "deals.parquet"
MONTH_DAYS = 365.25 / 12
QUIET_DAYS = 75                              # a deal with no filing for this long has ended
FITS_BETTER = 0.1                            # months, or three days
BUYS_BACK = ("drive", "santander-drive")     # their running total of net losses is after loans bought back once charged off


def month_end(period: int) -> dt.date:
    year, month = period // 12, period % 12 + 1
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def as_day(number: int) -> dt.date:
    """20220131 as a date. A day past the end of its month is read as the last one."""
    year, month, day = number // 10000, number // 100 % 100, number % 100
    return dt.date(year, month, min(day, calendar.monthrange(year, month)[1]))


def balances_as_of(notes: dict, cutoff: dt.date, stated: float | None) -> dt.date:
    """The day the opening balances show. A pool that opens at the balance the lender stated is the pool
    at the cutoff. Otherwise it is where the launch file ends or, when the first monthly file goes back
    over the same month, where the launch file begins."""
    launch, first = notes["launch_file"], notes["first_file"]
    if stated and abs(notes["opening_balance"] / 100 / stated - 1) < 0.0005 or not launch:
        return cutoff
    at_the_end = abs(first["opened"] - launch["closed"]) <= abs(first["opened"] - launch["opened"])
    day = as_day(launch["ends"]) if at_the_end else as_day(launch["begins"]) - dt.timedelta(days=1)
    return day if abs((day - cutoff).days) <= 45 and day < month_end(notes["first_period"]) else cutoff


def months_between(start: dt.date, end: dt.date) -> float:
    return (end - start).days / MONTH_DAYS


def first_length(files: list[dict], opening: float) -> float | None:
    """How many months the first period was, going by what it earned: its interest over the balance it opened
    with, against the middle one of the same for months 3 to 6."""
    left = {0: opening} | {r["month"]: r["end_balance"] for r in files}
    earned = {r["month"]: r["interest"] / left[r["month"] - 1] for r in files if r["month"] <= 6 and left.get(r["month"] - 1, 0) > 0}
    later = [earned[m] for m in (3, 4, 5, 6) if earned.get(m, 0) > 0]
    return earned[1] / statistics.median(later) if 1 in earned and len(later) >= 2 else None


def clock_starts(balances: dt.date, others: list[dt.date], end: dt.date, length: float | None) -> dt.date:
    """The day the first period's cash starts to count from. That is the day the opening balances show, unless
    another date the deal's papers give is at least three days closer to the interest the period brought in."""
    if length is None:
        return balances
    off = lambda day: abs(months_between(day, end) - length)
    best = min(others, key=off)
    return best if off(balances) - off(best) >= FITS_BETTER else balances


def _pool(deal: str, con: duckdb.DuckDBPyConnection) -> dict:
    """The pool at the cutoff, weighted by balance."""
    path = str(R.LOANS / f"{deal}.parquet").replace("\\", "/")
    weigh = lambda value, where="true": f"sum(case when {where} then {value} * opening_balance end) / nullif(sum(case when {where} then opening_balance end), 0)"
    share = lambda what: f"sum(case when {what} then opening_balance else 0 end) * 1.0 / nullif(sum(opening_balance), 0)"
    stated = lambda name: f"case when max({SQL[name]}) >= 0 then {share(SQL[name] + ' = 1')} end"            # blank only when no loan says
    row = con.sql(f"""select count(*) loans_counted, sum(opening_balance) / 100.0 opening_balance,
        {weigh('score * 1.0', f'coalesce({SCORE_OK}, false)')} score, {share(f'not coalesce({SCORE_OK}, false)')} no_score_share,
        {weigh('rate / 1e6', 'rate is not null')} rate, {weigh('term * 1.0', 'term > 0')} term,
        {weigh(f'least({LTV}, 3)', 'coalesce(vehicle_value, 0) > 0')} ltv, {weigh('pti / 1e6', 'pti between 1 and 1000000')} pti,
        {stated('used')} used_share, {stated('subsidized')} subsidized_share,
        {weigh('(term - months_left_0) * 1.0', 'months_left_0 > 0 and term >= months_left_0')} age_at_cutoff,
        sum((ending = {R.CHARGED_OFF})::int) loans_charged_off, sum((ending = {R.PAID_OFF})::int) loans_paid_off,
        sum((ending = {R.UNEXPLAINED})::int) loans_unexplained, sum((ending = {R.REMOVED})::int) loans_removed
        from read_parquet('{path}') where opening_balance > 0""")
    return dict(zip(row.columns, row.fetchall()[0]))


def bought_after_loss(lender: str, reports: list[dict]) -> float:
    """What the lender paid for loans it had already charged off. Santander's reports take it off the running
    total as "Other Adjustments," and leave it out of the month's net loss."""
    if lender not in BUYS_BACK or any(r["net_loss"] is None for r in reports):
        return 0.0
    last = max((r for r in reports if r["cum_net_loss"] is not None), key=lambda r: r["period"], default=None)
    return 0.0 if last is None else round(sum(r["net_loss"] for r in reports if r["period"] <= last["period"]) - last["cum_net_loss"], 2)


def _row(deal: str, prospectus: dict, check: dict, filings: list[dict], last_filing: dt.date, con) -> dict:
    notes = R.notes_of(deal)
    reports = pq.read_table(D.DEAL_MONTHS / f"{deal}.parquet").to_pylist()
    files = {r["period"]: r for r in pq.read_table(R.POOL / f"{deal}.parquet").to_pylist()}
    lender = next(x for x in ix.LENDERS if x.slug == jobs.lender_of(deal))
    pool = _pool(deal, con)
    cutoff = prospectus.get("cutoff")
    if cutoff is None:                                          # two deals were sold before the index starts
        first = min(r["period_start"] for r in reports if r["period_start"]) if any(r["period_start"] for r in reports) else month_end(notes["first_period"]).replace(day=1)
        cutoff = first - dt.timedelta(days=1)
    size = D.usual(reports, "pool_original") or prospectus.get("balance_stated")
    zero, first_end = balances_as_of(notes, cutoff, size), month_end(notes["first_period"])
    # The first period often covers a month and a half or two months, and it is given its true length.
    file_begins = as_day(notes["first_file"]["begins"]) - dt.timedelta(days=1)
    earned = first_length([{**r, "month": r["period"] - notes["first_period"] + 1} for r in files.values()], notes["opening_balance"])
    clock = clock_starts(zero, [d for d in (cutoff, file_begins) if d < first_end], first_end, earned)
    stretch, first_months = round(months_between(clock, first_end), 4), max(1, round(months_between(cutoff, first_end)))
    shared = [r for r in reports if r["period"] in files]
    told = sum(r["recovered"] or 0 for r in shared if r["recovered"] is not None)
    ours = sum(files[r["period"]]["recovery"] for r in shared if r["recovered"] is not None) / 100
    scale = round(told / ours, 6) if ours > 0 and told > 0 and len([r for r in shared if r["recovered"] is not None]) >= 0.9 * len(shared) else None
    last = max((r for r in reports), key=lambda r: r["period"])
    newest = max(r["filed"] for r in filings)
    ended = (last_filing - newest).days > QUIET_DAYS or (last["pool_end"] is not None and last["pool_end"] <= 0)
    size = size or pool["opening_balance"]
    return {"deal": deal, "lender": lender.slug, "lender_name": lender.name, "cik": filings[0]["cik"],
            "trust": next(r["name"] for r in filings), "sold": L.sale_date(filings), "cutoff": cutoff, "balances_as_of": zero, "clock_starts": clock, "first_earned": earned,
            "sale_year": L.sale_date(filings).year, "sale_quarter": f"{L.sale_date(filings).year}Q{(L.sale_date(filings).month + 2) // 3}",
            "first_period": notes["first_period"], "first_stretch": stretch, "first_months": first_months, "months": notes["months"],
            "age": notes["months"] - 1 + first_months, "last_period": notes["first_period"] + notes["months"] - 1,
            "last_filed": newest, "ended": ended, "pool": size, "loans": notes["loans"], **pool, "credit_group": credit_group(pool["score"]),
            "servicing_fee": D.yearly_fee(reports) or notes.get("servicing_fee"), "servicing_fee_in_file": notes.get("servicing_fee"), "recovery_scale": scale,
            "bought_after_loss": bought_after_loss(lender.slug, reports),
            "net_loss": last["cum_net_loss"], "net_loss_share": None if last["cum_net_loss"] is None or not size else last["cum_net_loss"] / size,
            "pool_left": None if last["pool_end"] is None or not size else last["pool_end"] / size,
            "keeps": prospectus.get("keeps"), "published_life": prospectus.get("life"), "published_to_call": prospectus.get("to_call"),
            "published_timing": prospectus.get("timing"), "prospectus": prospectus.get("link"),
            "unexplained_share": notes["unexplained_either_way"], "launch_used": notes["launch_used"],
            "known_at_sale": notes["known_at_sale"], "public_at_sale": notes["known_at_sale"] >= L.MOST,
            "reconciles": bool(check.get("passes")), "files": sum(1 for r in filings if r["form"] in ix.LOAN_FORMS)}


def build(only: list[str] | None = None) -> pa.Table:
    prospectuses = {r["deal"]: r for r in pq.read_table(F.OUT).to_pylist()}
    checks = {r["deal"]: r for r in pq.read_table(jobs.CHECKS).to_pylist()} if jobs.CHECKS.exists() else {}
    filings = jobs.by_deal(jobs.ALL_FORMS)
    last_filing = max(r["filed"] for rows in filings.values() for r in rows)
    con = duckdb.connect(config={"threads": 4, "memory_limit": "1GB"})
    stored = sorted(p.stem for p in R.POOL.glob("*.parquet") if (D.DEAL_MONTHS / p.name).exists() and (not only or p.stem in only))
    rows = [_row(d, prospectuses.get(d, {}), checks.get(d, {}), filings[d], last_filing, con) for d in stored]
    table = pa.Table.from_pylist(rows)
    if not only:
        pq.write_table(table, OUT.with_suffix(".part"), compression="zstd")
        OUT.with_suffix(".part").replace(OUT)
    return table
