"""The two sources that are not SEC filings: Treasury yields and LoanTape's delinquency benchmark."""
from __future__ import annotations

import csv
import datetime as dt
import io

import pyarrow as pa
import pyarrow.parquet as pq
import requests

from .. import config

TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
            "{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv")
LOANTAPE = ("https://raw.githubusercontent.com/wardera/auto-abs-benchmarks/HEAD/"
            "monthly_prime_subprime_delinquency.csv")
YIELDS = config.LAKE / "treasury.parquet"
BENCHMARK = config.LAKE / "loantape_delinquency.parquet"


def parse_yields(text: str) -> list[tuple[dt.date, float]]:
    """(day, 2-year par yield as a share) from one year's file."""
    rows = []
    for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        if r.get("2 Yr"):
            rows.append((dt.datetime.strptime(r["Date"], "%m/%d/%Y").date(), float(r["2 Yr"]) / 100))
    return rows


def yield_on(days: list[dt.date], yields: list[float], day: dt.date) -> float:
    """The yield on a day, or on the last trading day before it."""
    from bisect import bisect_right
    at = bisect_right(days, day) - 1
    if at < 0 or (day - days[at]).days > 7:
        raise ValueError(f"no Treasury yield within a week before {day}")
    return yields[at]


def load_yields(today: dt.date | None = None) -> int:
    today = today or dt.date.today()
    rows: list[tuple[dt.date, float]] = []
    for year in range(2016, today.year + 1):
        r = requests.get(TREASURY.format(year=year), timeout=60)
        r.raise_for_status()
        got = parse_yields(r.text)
        if not got:
            raise RuntimeError(f"no 2-year yields in the Treasury file for {year}")
        rows += got
    rows = sorted(set(rows))
    if len({d for d, _ in rows}) != len(rows):
        raise RuntimeError("the Treasury files give two yields for one day")
    YIELDS.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"day": pa.array([d for d, _ in rows], pa.date32()), "yield_2y": [y for _, y in rows]}), YIELDS)
    return len(rows)


def parse_benchmark(text: str) -> pa.Table:
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    return pa.table({
        "month": pa.array([dt.date.fromisoformat((r["report_month"] + "-01")[:10]) for r in rows], pa.date32()),
        "segment": [r["credit_segment"] for r in rows],
        "loans": [int(float(r["active_loans"])) for r in rows],
        "balance": [float(r["active_balance_usd"]) for r in rows],
        "late_30": [float(r["dq30_rate_pct"]) / 100 for r in rows],
        "late_60": [float(r["dq60_rate_pct"]) / 100 for r in rows],
    })


def load_benchmark() -> int:
    r = requests.get(LOANTAPE, timeout=60)
    r.raise_for_status()
    table = parse_benchmark(r.text)
    BENCHMARK.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, BENCHMARK)
    return table.num_rows
