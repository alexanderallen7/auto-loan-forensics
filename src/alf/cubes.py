"""Monthly cash and balances by group of loans, one file per deal.

The loan-by-month tables are far too big to go through for every question, so each deal is added up once
into five small tables:

  cash_rate_score   by interest rate band, credit score band and subsidy
  cash_rate_ltv     by interest rate band, new or used, loan-to-value band and subsidy
  late              by credit score band and how late the loan is
  ahead             by the band and lateness a loan had every third month: what was written off and recovered
                    on those loans afterwards, by how many months later. Bucket -1 is loans written off already
  paid              by month: principal from loans that were paid off in full that month

Month 0 is the cutoff. A loan the lender takes back in a deal's last month is counted as still open then,
because lenders code every loan that way when a deal is called. The cash tables also hold what was paid for loans
that were 60 or more days late the month before the lender bought them back, and the files' other money, mostly fees.
"""
from __future__ import annotations

import duckdb
import numpy as np
import pyarrow.parquet as pq

from . import config
from .groups import SQL
from .ingest import rules as R

OUT = config.LAKE / "cubes"
TABLES = {"cash_rate_score": ("rate_band", "score_band", "subsidized"),
          "cash_rate_ltv": ("rate_band", "used", "ltv_band", "subsidized"),
          "late": ("score_band", "bucket")}
EVERY_TABLE = (*TABLES, "ahead", "paid")
EVERY = 3                                          # months between the starting points of `ahead`
STRETCHES = (3, 6, 12, 18, 24, 36, 60)             # where each stretch of months ahead ends
LATE = "(case when days_late < 1 then 0 when days_late < 30 then 1 when days_late < 60 then 2 when days_late < 90 then 3 else 4 end)"
FIFTHS = 5
SERIOUSLY_LATE = 60                                # days
LATE_NAMES = ["on time", "1 to 29 days late", "30 to 59 days late", "60 to 89 days late", "90 or more days late"]


def lateness(days_late: np.ndarray) -> np.ndarray:
    """LATE for an array of days."""
    return np.searchsorted((1, 30, 60, 90), days_late, side="right")


def _path(folder, deal: str) -> str:
    return "read_parquet('" + str(folder / f"{deal}.parquet").replace("\\", "/") + "')"


def _start(deal: str, threads: int, memory: str, extra: str = "", join: str = "", only: str = "true") -> duckdb.DuckDBPyConnection:
    """Two tables every query below works from: `l`, one row per loan with its bands, and `m`, its months."""
    last = R.notes_of(deal)["months"]
    con = duckdb.connect(config={"threads": threads, "memory_limit": memory})
    con.sql(f"""create temp table l as select loan, opening_balance, rate, days_late_0, ending, end_month, last_month,
                {', '.join(f'{sql}::tinyint {name}' for name, sql in SQL.items())}{extra} from {_path(R.LOANS, deal)} {join} where {only}""")
    # In the last month a loan taken back is put back at the balance that was paid for it.
    con.sql(f"""create temp table m as
        select m.loan, m.month, m.interest::bigint interest, m.principal::bigint principal, m.recovery::bigint recovery, m.chargeoff::bigint chargeoff,
               m.adjustment::bigint adjustment, m.other::bigint other,
               case when back then 0 else m.repurchase end::bigint repurchase,
               case when back then m.repurchase else greatest(m.balance, 0) end::bigint balance,
               case when gone and not back and late_before >= {SERIOUSLY_LATE} then m.repurchase else 0 end::bigint bought_late,
               m.days_late, l.* exclude (loan)
        from (select m.*, (l.ending = {R.REMOVED} and m.month = l.end_month and m.repurchase > 0) gone, gone and m.month = {last} back,
                     coalesce(lag(m.days_late) over (partition by m.loan order by m.month), l.days_late_0) late_before
              from {_path(R.MONTHS, deal)} m join l using (loan)) m join l using (loan)""")
    return con


def _cash(keys: tuple[str, ...]) -> str:
    by = ", ".join(keys)
    return f"""
        select 0::smallint as "month", {by}, count(*)::int loans, sum(opening_balance)::bigint balance,
               sum(case when days_late_0 >= 60 then opening_balance else 0 end)::bigint late_balance, 0::bigint interest, 0::bigint principal,
               0::bigint recovery, 0::bigint repurchase, 0::bigint chargeoff, 0::bigint adjustment, 0::int charged_off_loans,
               0::bigint bought_late, 0::int bought_late_loans, 0::bigint other, 0::bigint sold_first,
               sum(opening_balance * coalesce(rate, 0) / 1e6)::bigint promised                            -- a year's interest at the loans' own rates
        from l where opening_balance > 0 group by all
        union all
        select "month", {by}, sum((balance > 0)::int)::int, sum(balance)::bigint, sum(case when days_late >= 60 then balance else 0 end)::bigint,
               sum(interest)::bigint, sum(principal)::bigint, sum(recovery)::bigint, sum(repurchase)::bigint, sum(chargeoff)::bigint, sum(adjustment)::bigint,
               sum((ending = {R.CHARGED_OFF} and end_month = "month")::int)::int,
               sum(bought_late)::bigint, sum((bought_late > 0)::int)::int, sum(other)::bigint,
               sum(case when ending = {R.CHARGED_OFF} and end_month = "month" then principal else 0 end)::bigint,        -- at some lenders, what the car sold for
               0::bigint
        from m group by all"""


def _write(con: duckdb.DuckDBPyConnection, table: str, deal: str, query: str) -> int:
    got = con.sql(f"select * from ({query}) order by all").arrow()
    got = got.read_all() if hasattr(got, "read_all") else got
    folder = OUT / table
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{deal}.parquet"
    pq.write_table(got, path.with_suffix(".part"), compression="zstd")
    path.with_suffix(".part").replace(path)
    return got.num_rows


def by_risk(deal: str, risk: str, threads: int = 2, memory: str = "900MB") -> int:
    """Cash by interest rate band and fifth of predicted risk within the band, for a deal the model never saw.
    `risk` is the file with each loan's prediction. A loan that was in an earlier deal is left out. Loans with
    a subsidized rate get fifths of their own, so the others can be read without them."""
    fifth = f", ntile({FIFTHS}) over (partition by {SQL['rate_band']}, {SQL['subsidized']} order by risk_boosted, loan)::tinyint - 1 fifth"
    con = _start(deal, threads, memory, fifth, f"filed join read_parquet('{str(risk).replace(chr(92), '/')}') predicted using (loan)", "fresh and opening_balance > 0")
    rows = _write(con, "cash_rate_fifth", deal, _cash(("rate_band", "fifth", "subsidized")))
    con.close()
    return rows


def _ahead() -> str:
    stretch = "case " + " ".join(f"when later - start <= {end} then {i}" for i, end in enumerate(STRETCHES)) + f" else {len(STRETCHES)} end"
    return f"""
        with flows as (select loan, "month" as later, chargeoff, recovery from m where chargeoff <> 0 or recovery <> 0),
             starts as (select loan, 0 as start, score_band, {LATE.replace('days_late', 'days_late_0')} as bucket from l where opening_balance > 0
                        union all select loan, "month", score_band, {LATE} from m where balance > 0 and "month" % {EVERY} = 0),
             every_start as (select distinct start from starts)
        select start::smallint as start, coalesce(s.score_band, -2)::tinyint score_band, coalesce(s.bucket, -1)::tinyint bucket, ({stretch})::tinyint stretch,
               sum(chargeoff)::bigint chargeoff, sum(recovery)::bigint recovery
        from flows f join every_start e on f.later > e.start left join starts s using (loan, start) group by all"""


def build(deal: str, threads: int = 2, memory: str = "900MB") -> dict[str, int]:
    con = _start(deal, threads, memory)
    sizes = {"ahead": _write(con, "ahead", deal, _ahead()),
             "paid": _write(con, "paid", deal, f"""select "month", sum(principal)::bigint principal, count(*)::int loans from m
                                                   where ending = {R.PAID_OFF} and end_month = "month" group by 1""")}
    for table, keys in TABLES.items():
        if table == "late":
            by = "score_band"
            query = f"""
                select 0::smallint as "month", {by}, {LATE.replace('days_late', 'days_late_0')}::tinyint bucket, count(*)::int loans, sum(opening_balance)::bigint balance,
                       0::bigint chargeoff, 0::bigint recovery from l where opening_balance > 0 group by 1, 2, 3
                union all
                select "month", {by}, (case when balance > 0 then {LATE} else -1 end)::tinyint, sum((balance > 0)::int)::int, sum(balance)::bigint,
                       sum(chargeoff)::bigint, sum(recovery)::bigint from m group by 1, 2, 3"""
        else:
            query = _cash(keys)
        sizes[table] = _write(con, table, deal, query)
    con.close()
    return sizes
