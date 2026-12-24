"""Treasury yields and the LoanTape benchmark, from a few lines in each source's layout."""
from __future__ import annotations

import datetime as dt

import pytest

from alf.ingest import outside

TREASURY = '''Date,"1 Mo","1.5 Month","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr"
12/31/2025,4.10,4.11,4.09,4.05,4.01,3.95,3.80,3.61,3.60
12/30/2025,4.10,4.11,4.09,4.05,4.01,3.95,3.80,3.59,3.60
12/26/2025,4.10,4.11,4.09,4.05,4.01,3.95,3.80,,3.60
'''
LOANTAPE = '''report_month,credit_segment,active_loans,active_balance_usd,dq30_rate_pct,dq60_rate_pct
2026-09,Prime,3500000,61000000000.50,1.50,0.40
2026-09,Subprime,1400000,19000000000,16.25,5.75
'''


def test_yields_are_shares_and_gaps_are_skipped():
    got = outside.parse_yields(TREASURY)
    assert got == [(dt.date(2025, 12, 31), pytest.approx(0.0361)), (dt.date(2025, 12, 30), pytest.approx(0.0359))]


def test_a_weekend_takes_the_last_trading_day_before_it():
    days, yields = [dt.date(2022, 4, 28), dt.date(2022, 4, 29)], [0.026, 0.027]
    assert outside.yield_on(days, yields, dt.date(2022, 4, 30)) == 0.027
    assert outside.yield_on(days, yields, dt.date(2022, 4, 28)) == 0.026
    with pytest.raises(ValueError):
        outside.yield_on(days, yields, dt.date(2022, 4, 27))           # nothing before it
    with pytest.raises(ValueError):
        outside.yield_on(days, yields, dt.date(2022, 6, 1))            # a hole in the file


def test_benchmark_rates_are_shares():
    row = outside.parse_benchmark(LOANTAPE).to_pylist()[1]
    assert row == {"month": dt.date(2026, 9, 1), "segment": "Subprime", "loans": 1_400_000, "balance": 19e9,
                   "late_30": pytest.approx(0.1625), "late_60": pytest.approx(0.0575)}
