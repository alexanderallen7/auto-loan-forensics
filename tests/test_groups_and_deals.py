"""Bands, the date a deal's balances show, and the monthly tables by group."""
from __future__ import annotations

import datetime as dt

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from alf import config, cubes, deals, groups
from alf.ingest import rules as R


def test_bands_put_each_edge_in_the_band_above_it():
    rows = pa.table({"rate": [0, 39_999, 40_000, 199_999, 200_000, 280_000, None], "score": [499, 500, 0, 901, 779, 780, None],
                     "amount": [79_99, 80_00, 100_00, 119_99, 140_00, 50_00, 50_00], "vehicle_value": [100_00] * 5 + [0, None],
                     "new_used": [1, 2, 4, 2, 1, 1, None], "subvented": [1, 2, 4, 3, 64, 0, None]})
    got = duckdb.sql(f"select {', '.join(f'{sql} {name}' for name, sql in groups.SQL.items())} from rows").fetchall()
    names = list(groups.SQL)
    band = lambda what: [r[names.index(what)] for r in got]
    assert band("rate_band") == [0, 0, 1, 8, 9, 13, -1]
    assert band("score_band") == [0, 1, -1, -1, 7, 8, -1]          # 0 and 901 are not credit scores
    assert band("ltv_band") == [0, 1, 2, 2, 4, -1, -1]
    assert band("used") == [0, 1, -1, 1, 0, 0, -1]
    assert band("subsidized") == [0, 1, 1, 1, 1, -1, -1]           # any code but "no subsidy", alone or with it
    assert len(groups.RATE_NAMES) == len(config.RATE_EDGES) and len(groups.SCORE_NAMES) == len(config.SCORE_EDGES)
    assert (groups.name("rate_band", 13), groups.name("score_band", 1), groups.name("score_band", -1)) == ("28% and up", "500 to 539", "no score")


def notes(opened: float, launch: tuple | None, first: tuple, period: int = 2022 * 12 + 1) -> dict:
    side = lambda x: x and dict(zip(("begins", "ends", "opened", "closed"), x))
    return {"opening_balance": opened, "launch_file": side(launch), "first_file": side(first), "first_period": period}


@pytest.mark.parametrize("what, cutoff, stated, given, expected", [
    ("Exeter 2022-1: the files run by calendar month", dt.date(2022, 1, 23), 871.8,
     notes(86498, (20220101, 20220131, 87480, 86498), (20220201, 20220228, 86498, 84590)), dt.date(2022, 1, 31)),
    ("Carvana 2021-N1: the pool opens at the balance in the prospectus", dt.date(2021, 3, 7), 400.0,
     notes(40000, (20210201, 20210228, 40000, 40000), (20210301, 20210331, 40000, 39320), 2021 * 12 + 2), dt.date(2021, 3, 7)),
    ("the first monthly file goes back over the launch file's month", dt.date(2019, 6, 3), 503.0,
     notes(50378, (20190601, 20190630, 50378, 48520), (20190601, 20190731, 50378, 46490), 2019 * 12 + 6), dt.date(2019, 5, 31)),
    ("no launch file", dt.date(2017, 3, 31), None, notes(1000, None, (20170401, 20170430, 1000, 900), 2017 * 12 + 3), dt.date(2017, 3, 31)),
    ("a launch file dated long before the sale is not believed", dt.date(2022, 1, 31), 500.0,
     notes(40000, (20210801, 20210831, 41000, 40000), (20220201, 20220228, 40000, 39000)), dt.date(2022, 1, 31))])
def test_the_day_the_opening_balances_show(what, cutoff, stated, given, expected):
    assert deals.balances_as_of(given, cutoff, stated) == expected, what


def test_the_first_period_gets_its_true_length():
    assert round(deals.months_between(dt.date(2020, 5, 31), dt.date(2020, 7, 31)), 2) == 2.00
    assert round(deals.months_between(dt.date(2022, 1, 31), dt.date(2022, 2, 28)), 2) == 0.92


def test_how_long_a_first_period_was_going_by_its_interest():
    month = lambda m, interest, left: dict(month=m, interest=interest, end_balance=left)
    files = [month(1, 200, 9000), month(2, 90, 8000), month(3, 80, 7000), month(4, 70, 6000), month(5, 66, 5000), month(6, 50, 4000)]
    assert deals.first_length(files, 10_000) == pytest.approx(0.02 / 0.01)              # 2% of the balance, where 1% a month is usual
    assert deals.first_length(files[:3], 10_000) is None                                # one later month is too few to go by
    assert deals.first_length(files, 0) is None


@pytest.mark.parametrize("what, balances, cutoff, begins, end, length, expected", [
    ("Carvana 2024-P2 opens at the end of April and earned one month by the end of June", dt.date(2024, 4, 30), dt.date(2024, 5, 28), dt.date(2024, 6, 1), dt.date(2024, 6, 30), 0.98, dt.date(2024, 5, 31)),
    ("BMW 2020-A's first file is dated July and holds two months", dt.date(2020, 5, 31), dt.date(2020, 5, 31), dt.date(2020, 7, 1), dt.date(2020, 7, 31), 1.96, dt.date(2020, 5, 31)),
    ("Hyundai 2021-A was cut off on March 15 and its file covers all of March", dt.date(2021, 3, 15), dt.date(2021, 3, 15), dt.date(2021, 3, 1), dt.date(2021, 3, 31), 0.97, dt.date(2021, 2, 28)),
    ("Hyundai 2022-C shows balances from September 30 and interest from October 4", dt.date(2022, 9, 30), dt.date(2022, 10, 4), dt.date(2022, 10, 1), dt.date(2022, 10, 31), 0.83, dt.date(2022, 10, 4)),
    ("Exeter 2022-1: another date fits better by less than three days", dt.date(2022, 1, 31), dt.date(2022, 1, 23), dt.date(2022, 2, 1), dt.date(2022, 2, 28), 1.06, dt.date(2022, 1, 31)),
    ("a deal too new to tell", dt.date(2026, 7, 9), dt.date(2026, 7, 9), dt.date(2026, 7, 1), dt.date(2026, 7, 31), None, dt.date(2026, 7, 9))])
def test_the_day_the_clock_starts(what, balances, cutoff, begins, end, length, expected):
    assert deals.clock_starts(balances, [cutoff, begins - dt.timedelta(days=1)], end, length) == expected, what


def test_what_a_lender_paid_for_loans_it_had_charged_off():
    reports = [dict(period=1, net_loss=100.0, cum_net_loss=100.0), dict(period=2, net_loss=80.0, cum_net_loss=150.0), dict(period=3, net_loss=50.0, cum_net_loss=195.5)]
    assert deals.bought_after_loss("drive", reports) == 34.5
    assert deals.bought_after_loss("toyota", reports) == 0.0                   # only Santander's reports work this way
    assert deals.bought_after_loss("drive", [*reports, dict(period=4, net_loss=None, cum_net_loss=195.5)]) == 0.0


def test_monthly_tables_add_up_to_the_loans(tmp_path, monkeypatch):
    """Three loans over three months: one pays, one is written off, and one is taken out when the deal ends."""
    for module, name in ((R, "LOANS"), (R, "MONTHS"), (cubes, "OUT")):
        monkeypatch.setattr(module, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(R, "notes_of", lambda deal: {"months": 3})
    base = dict(rate=[180_000] * 3, score=[600, 700, None], amount=[10_000_00] * 3, vehicle_value=[9_000_00] * 3, new_used=[2, 2, 2], subvented=[1, 1, 1])
    pq.write_table(pa.table({"loan": pa.array([0, 1, 2], pa.int32()), **base, "opening_balance": [1000_00, 2000_00, 3000_00], "days_late_0": [0, 65, 0],
                             "ending": [R.OPEN, R.CHARGED_OFF, R.REMOVED], "end_month": [3, 2, 3], "last_month": [3, 3, 3]}), tmp_path / "loans" / "d.parquet")
    zero = dict.fromkeys(("interest", "principal", "other", "adjustment", "chargeoff", "recovery", "repo_proceeds", "repurchase"), 0)
    rows = [dict(zero, loan=0, month=m, balance=1000_00 - 100_00 * m, principal=100_00, interest=15_00, days_late=0) for m in (1, 2, 3)]
    rows += [dict(zero, loan=1, month=1, balance=2000_00, days_late=95), dict(zero, loan=1, month=2, balance=0, chargeoff=2000_00, days_late=0),
             dict(zero, loan=1, month=3, balance=0, recovery=700_00, days_late=0)]
    rows += [dict(zero, loan=2, month=m, balance=3000_00, days_late=0) for m in (1, 2)] + [dict(zero, loan=2, month=3, balance=0, repurchase=3000_00, days_late=0)]
    pq.write_table(pa.Table.from_pylist([{**r, "loan": r["loan"]} for r in rows]), tmp_path / "months" / "d.parquet")
    cubes.build("d", threads=1)
    got = {k: pq.read_table(tmp_path / "out" / k / "d.parquet").to_pylist() for k in cubes.TABLES}
    total = lambda table, what, **where: sum(r[what] for r in got[table] if all(r[k] == v for k, v in where.items()))
    for table in ("cash_rate_score", "cash_rate_ltv"):
        assert total(table, "balance", month=0) == 6000_00 and total(table, "late_balance", month=0) == 2000_00 and total(table, "loans", month=0) == 3
        assert (total(table, "principal"), total(table, "chargeoff"), total(table, "recovery"), total(table, "charged_off_loans")) == (300_00, 2000_00, 700_00, 1)
        # the loan taken out in the last month is put back at its balance, because the deal was called
        assert total(table, "balance", month=3) == 700_00 + 3000_00 and total(table, "repurchase") == 0
    assert total("cash_rate_score", "balance", month=0, score_band=-1) == 3000_00
    assert total("late", "balance", month=1, bucket=4) == 2000_00 and total("late", "loans", month=1) == 3
    assert pq.read_table(tmp_path / "out" / "paid" / "d.parquet").num_rows == 0      # nobody paid off
    # Loan 1 was 65 days late at the cutoff. It was written off in month 2 and paid 700 in month 3, both inside three months.
    ahead = pq.read_table(tmp_path / "out" / "ahead" / "d.parquet").to_pylist()
    assert [(r["start"], r["bucket"], r["stretch"], r["chargeoff"], r["recovery"]) for r in ahead] == [(0, 3, 0, 2000_00, 700_00)]


def test_a_car_sold_before_the_charge_off_shows_as_principal_in_that_month(tmp_path, monkeypatch):
    """Ford books the sale of the car as principal and writes off only the rest. The tables keep that principal by itself."""
    for module, name in ((R, "LOANS"), (R, "MONTHS"), (cubes, "OUT")):
        monkeypatch.setattr(module, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(R, "notes_of", lambda deal: {"months": 3})
    pq.write_table(pa.table({"loan": pa.array([0, 1], pa.int32()), "rate": [180_000] * 2, "score": [600] * 2, "amount": [10_000_00] * 2, "vehicle_value": [9_000_00] * 2, "new_used": [2] * 2, "subvented": [1] * 2,
                             "opening_balance": [1000_00] * 2, "days_late_0": [0] * 2, "ending": [R.CHARGED_OFF, R.PAID_OFF], "end_month": [2, 2], "last_month": [3, 2]}), tmp_path / "loans" / "d.parquet")
    zero = dict.fromkeys(("interest", "principal", "other", "adjustment", "chargeoff", "recovery", "repo_proceeds", "repurchase"), 0)
    pq.write_table(pa.Table.from_pylist([dict(zero, loan=0, month=1, balance=950_00, principal=50_00, days_late=65), dict(zero, loan=0, month=2, balance=0, principal=600_00, chargeoff=350_00, days_late=0),
                                         dict(zero, loan=0, month=3, balance=0, recovery=40_00, days_late=0), dict(zero, loan=1, month=1, balance=900_00, principal=100_00, days_late=0),
                                         dict(zero, loan=1, month=2, balance=0, principal=900_00, days_late=0)]), tmp_path / "months" / "d.parquet")
    cubes.build("d", threads=1)
    for table in ("cash_rate_score", "cash_rate_ltv"):
        assert pq.read_table(tmp_path / "out" / table / "d.parquet").to_pandas().groupby("month").sold_first.sum().tolist() == [0, 0, 600_00, 0]


def test_loans_bought_back_while_late_are_added_up_by_themselves(tmp_path, monkeypatch):
    """Four loans go back to the lender: one 65 days late the month before, one that was late at the cutoff, one on time, and one
    65 days late as the deal is called. The last one is put back as open, and the third says nothing about losses."""
    for module, name in ((R, "LOANS"), (R, "MONTHS"), (cubes, "OUT")):
        monkeypatch.setattr(module, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(R, "notes_of", lambda deal: {"months": 3})
    n = 4
    pq.write_table(pa.table({"loan": pa.array(range(n), pa.int32()), "rate": [180_000] * n, "score": [600] * n, "amount": [10_000_00] * n, "vehicle_value": [9_000_00] * n, "new_used": [2] * n, "subvented": [1] * n,
                             "opening_balance": [1000_00] * n, "days_late_0": [0, 70, 0, 0], "ending": [R.REMOVED] * n, "end_month": [2, 1, 2, 3], "last_month": [2, 1, 2, 3]}), tmp_path / "loans" / "d.parquet")
    zero = dict.fromkeys(("interest", "principal", "other", "adjustment", "chargeoff", "recovery", "repo_proceeds", "repurchase"), 0)
    gone = lambda loan, month, late: dict(zero, loan=loan, month=month, balance=0, repurchase=1000_00, days_late=late)
    stays = lambda loan, month, late, **more: dict(zero, loan=loan, month=month, balance=1000_00, days_late=late, **more)
    pq.write_table(pa.Table.from_pylist([stays(0, 1, 65), gone(0, 2, 95), gone(1, 1, 0), stays(2, 1, 5), gone(2, 2, 0), stays(3, 1, 0) | {"other": 25_00}, stays(3, 2, 65), gone(3, 3, 95)]), tmp_path / "months" / "d.parquet")
    cubes.build("d", threads=1)
    for table in ("cash_rate_score", "cash_rate_ltv"):
        got = pq.read_table(tmp_path / "out" / table / "d.parquet").to_pandas().groupby("month")[["repurchase", "bought_late", "bought_late_loans", "other"]].sum()
        assert got.bought_late.tolist() == [0, 1000_00, 1000_00, 0] and got.bought_late_loans.tolist() == [0, 1, 1, 0]
        assert got.repurchase.tolist() == [0, 1000_00, 2000_00, 0] and got.other.tolist() == [0, 25_00, 0, 0]


def test_fifths_of_risk_are_taken_among_loans_whose_rate_was_set_the_same_way(tmp_path, monkeypatch):
    """Ten loans at one rate have a subsidy and are the safest. Counted together, they would fill the lower fifths."""
    for module, name in ((R, "LOANS"), (R, "MONTHS"), (cubes, "OUT")):
        monkeypatch.setattr(module, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(R, "notes_of", lambda deal: {"months": 1})
    n, half = 20, 10
    pq.write_table(pa.table({"loan": pa.array(range(n), pa.int32()), "rate": [50_000] * n, "score": [700] * n, "amount": [10_000_00] * n, "vehicle_value": [9_000_00] * n, "new_used": [2] * n,
                             "subvented": [1] * half + [2] * half, "opening_balance": [1000_00] * n, "days_late_0": [0] * n, "ending": [R.OPEN] * n, "end_month": [1] * n, "last_month": [1] * n}), tmp_path / "loans" / "d.parquet")
    zero = dict.fromkeys(("principal", "other", "adjustment", "chargeoff", "recovery", "repo_proceeds", "repurchase"), 0)
    pq.write_table(pa.Table.from_pylist([dict(zero, loan=i, month=1, balance=1000_00, interest=4_00, days_late=0) for i in range(n)]), tmp_path / "months" / "d.parquet")
    pq.write_table(pa.table({"loan": pa.array(range(n), pa.int32()), "risk_boosted": [0.1 + 0.01 * i for i in range(half)] + [0.001 * i for i in range(half)], "fresh": [True] * n}), tmp_path / "risk.parquet")
    cubes.by_risk("d", tmp_path / "risk.parquet", threads=1)
    got = pq.read_table(tmp_path / "out" / "cash_rate_fifth" / "d.parquet").to_pylist()
    assert {(r["subsidized"], r["fifth"]): r["loans"] for r in got if r["month"] == 0} == {(s, f): 2 for s in (0, 1) for f in range(5)}
