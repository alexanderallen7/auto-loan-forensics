"""The Python side of the Excel model: a deal's months, its scenarios, and who gets the cash."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from alf import dealmodel as M

JAN = 2022 * 12


@pytest.fixture
def deal(tmp_path, monkeypatch):
    """Three months of a small pool. In the second month the reports give no running total."""
    monkeypatch.setattr(M.cubes, "OUT", tmp_path), monkeypatch.setattr(M.D, "DEAL_MONTHS", tmp_path / "reports")
    for folder in ("cash_rate_score", "paid", "reports"):
        (tmp_path / folder).mkdir()
    rows = [dict(month=0, balance=1000_00, interest=0, principal=0, recovery=0, repurchase=0, chargeoff=0), dict(month=1, balance=900_00, interest=20_00, principal=70_00, recovery=5_00, repurchase=0, chargeoff=30_00),
            dict(month=2, balance=780_00, interest=18_00, principal=80_00, recovery=10_00, repurchase=15_00, chargeoff=25_00), dict(month=3, balance=0, interest=15_00, principal=760_00, recovery=4_00, repurchase=0, chargeoff=20_00)]
    pq.write_table(pa.Table.from_pylist(rows), tmp_path / "cash_rate_score" / "d.parquet")
    pq.write_table(pa.Table.from_pylist([dict(month=1, principal=30_00, loans=1), dict(month=3, principal=700_00, loans=9)]), tmp_path / "paid" / "d.parquet")
    pq.write_table(pa.Table.from_pylist([dict(period=JAN, charged_off=30.0, net_loss=25.0, cum_net_loss=25.0), dict(period=JAN + 1, charged_off=25.0, net_loss=15.0, cum_net_loss=None),
                                         dict(period=JAN + 2, charged_off=20.0, net_loss=16.0, cum_net_loss=52.0)]), tmp_path / "reports" / "d.parquet")
    return SimpleNamespace(deal="d", lender="l", credit_group="prime", first_period=JAN, first_months=1, recovery_scale=1.0, pool=1000.0, servicing_fee=0.012, ended=True, pool_left=0.0)


def test_a_deals_months_add_up_to_its_own_reports(deal):
    h = M.history(deal)
    assert (h.charged_off - h.recovered).round(2).tolist() == [25.0, 15.0, 12.0]          # the last month makes up the running total of 52
    assert h.payoffs.tolist() == [30.0, 15.0, 700.0] and h.regular.tolist() == [40.0, 80.0, 60.0]
    assert h.other.tolist() == [0.0, 0.0, 0.0] and h.closing.tolist() == [900.0, 780.0, 0.0]
    assert h.age.tolist() == [1, 2, 3] and set(h.source) == {"Reported"}


def _reports(tmp_path, rows: list[tuple]) -> None:
    pq.write_table(pa.Table.from_pylist([dict(period=JAN + i, charged_off=a, net_loss=b, cum_net_loss=c) for i, (a, b, c) in enumerate(rows)]), tmp_path / "reports" / "d.parquet")


def test_a_loan_file_that_is_ahead_of_the_reports_waits(deal, tmp_path):
    _reports(tmp_path, [(30.0, 25.0, 25.0), (25.0, 15.0, 40.0)])
    h = M.history(deal)
    assert h.month.tolist() == [1, 2] and (h.charged_off - h.recovered).sum() == pytest.approx(40.0) and h.closing.iloc[-1] == 780.0


def test_a_last_report_without_a_loan_file_is_still_a_month(deal, tmp_path):
    _reports(tmp_path, [(30.0, 25.0, 25.0), (25.0, 15.0, 40.0), (20.0, 12.0, 52.0), (6.0, -2.0, 50.0)])
    rows = pq.read_table(tmp_path / "cash_rate_score" / "d.parquet").to_pylist()
    rows[-1] |= dict(balance=500_00, principal=260_00)                                     # the third month leaves 500 open
    pq.write_table(pa.Table.from_pylist(rows), tmp_path / "cash_rate_score" / "d.parquet")
    pq.write_table(pa.Table.from_pylist([dict(month=1, principal=30_00, loans=1)]), tmp_path / "paid" / "d.parquet")
    h = M.history(deal)
    last = h.iloc[-1]
    assert h.month.tolist() == [1, 2, 3, 4] and h.age.tolist() == [1, 2, 3, 4] and (h.charged_off - h.recovered).sum() == pytest.approx(50.0)
    assert last.opening == 500.0 and last.closing == 494.0 and last.charged_off == 6.0 and last.recovered == 8.0 and last.interest == pytest.approx(500 * 15 / 780, abs=0.01)


def pool(months: int = 40, loss: float = 0.01, left: float = 0.08) -> pd.DataFrame:
    """A made-up record: the same rates every month, bought out when little is left."""
    rows, balance = [], 1000.0
    for m in range(1, months + 1):
        line = dict(month=m, opening=balance, regular=balance * 0.025, payoffs=balance * 0.02, charged_off=balance * loss, other=balance * 0.0001, interest=balance * 0.012, recovered=balance * loss * 0.4)
        balance -= line["regular"] + line["payoffs"] + line["charged_off"] + line["other"]
        rows.append(line | {"closing": balance})
        if balance <= left * 1000:
            break
    return pd.DataFrame(rows)


CLASSES = pd.DataFrame({"class": ["A", "B", "C"], "original": [600.0, 250.0, 100.0], "rate": [0.03, 0.04, 0.06]})


def test_the_base_case_gives_the_record_back():
    base = pool()
    got = M.cash(M.rates(base, 1000.0, 0.012, 1), M.Scenario("Base"))
    n = len(base)
    assert np.allclose(got["closing"][:n - 1], base.closing[:-1]) and got["called"][n - 1] == pytest.approx(base.closing.iloc[-1])
    assert got["net_loss"].sum() == pytest.approx((base.charged_off - base.recovered).sum()) and got["opening"][n:].sum() == 0


@pytest.mark.parametrize("scenario", [*M.SCENARIOS, M.Scenario("lose nearly all of it", 90, 0.5, 0.1), M.Scenario("no losses", 0, 0, 3)], ids=lambda s: s.name)
def test_every_dollar_is_accounted_for(scenario):
    r = M.rates(pool(), 1000.0, 0.012, 2, 5.0)
    got = M.cash(r, scenario)
    assert sum(got[k].sum() for k in ("regular", "payoffs", "charged_off", "other", "called")) == pytest.approx(1000.0)
    assert (got["closing"] >= 0).all() and (got["charged_off"] >= 0).all() and got["reserve"].sum() == 5.0
    assert got["fee"][0] == pytest.approx(1000 * 0.012 / 12 * 2)                          # the first report covers two months
    paid = M.pay(got, CLASSES)
    assert paid["interest"].sum() + paid["paid"][-1] == pytest.approx(got["cash"].sum() + 5.0)
    assert paid["left_over"].sum() == pytest.approx(max(0.0, paid["paid"][-1] - 950.0)) and (np.diff(paid["owed"], axis=0) <= 1e-9).all()


def test_the_top_class_is_paid_first_and_interest_never_comes_out_of_what_was_paid():
    got = {"cash": np.zeros(M.MONTHS), "reserve": np.zeros(M.MONTHS)}
    got["cash"][:3] = 400.0, 300.0, 1.0
    paid = M.pay(got, CLASSES)
    due = 600 * 0.03 / 12 + 250 * 0.04 / 12 + 100 * 0.06 / 12
    assert paid["interest"][0] == pytest.approx(due) and paid["owed"][0].tolist() == pytest.approx([600 - (400 - due), 250.0, 100.0])
    assert paid["owed"][1][0] == 0 and paid["interest"][2] == 1.0                         # all of the third month's cash is interest
    assert (paid["owed"][2:] == paid["owed"][1]).all() and paid["left_over"].sum() == 0


def test_the_reserve_account_pays_out_when_the_pool_runs_out():
    base = pool()
    got = M.cash(M.rates(base, 1000.0, 0.012, 1, 25.0), M.Scenario("Base"))
    assert np.flatnonzero(got["reserve"]).tolist() == [len(base) - 1]


@pytest.mark.parametrize("scenario", M.SCENARIOS, ids=lambda s: s.name)
def test_break_evens_read_between_levels_are_close_to_exact(scenario):
    r = M.rates(pool(), 1000.0, 0.012, 1, 5.0)
    got, grid = M.break_even(r, CLASSES, scenario)
    assert (np.diff(got) < 0).all()                                                       # the lower the class, the less it can take
    for i, value in enumerate(got):
        assert value == pytest.approx(M.break_even_exactly(r, i, CLASSES, scenario), abs=0.001)
    assert np.isnan(M.break_even(r, pd.DataFrame({"class": ["A"], "original": [5000.0], "rate": [0.03]}), scenario)[0][0])      # never covered


def test_an_open_deal_follows_its_forecast_and_ends_where_the_lender_buys_the_rest():
    ended = [SimpleNamespace(deal=f"old{i}", lender="l", credit_group="prime", ended=True, pool_left=0.08) for i in range(3)]
    past = {r.deal: pool().assign(age=lambda d: d.month, period=lambda d: JAN + d.month, source="Reported") for r in ended}
    now = pool().iloc[:20].assign(age=lambda d: d.month, period=lambda d: JAN + d.month, source="Reported")
    row = SimpleNamespace(deal="new", lender="l", credit_group="prime", ended=False, pool_left=None, pool=1000.0, age=20)
    run = M.run_off(pd.DataFrame([vars(r) for r in ended]), past)
    path = {"net": 0.07} | {f"at_{m}": 0.07 + 0.03 * min(m, 24) / 24 for m in M.FORECAST_ENDS[1:]}
    base = M.base_case(row, now, path, run)
    ahead = base[base.source == "Forecast"]
    assert base.month.tolist() == list(range(1, len(base) + 1)) and ahead.opening.iloc[0] == pytest.approx(now.closing.iloc[-1], abs=0.01)
    assert (ahead.charged_off - ahead.recovered).to_numpy() == pytest.approx(np.full(len(ahead), 1000 * 0.03 / 24), abs=0.011)
    assert ahead.closing.iloc[-1] <= 80 < ahead.closing.iloc[-2] and (ahead.opening - ahead.regular - ahead.payoffs - ahead.charged_off - ahead.other - ahead.closing).abs().max() < 0.005
    assert M.base_case(SimpleNamespace(ended=True), now, path, run) is now
    row.age, so_far = 21, (now.charged_off - now.recovered).sum() / 1000                   # the newest loan file is a month ahead of the reports
    path = {"net": so_far + 0.002} | {f"at_{m}": so_far + 0.002 + 0.03 * min(m, 24) / 24 for m in M.FORECAST_ENDS[1:]}
    later = M.base_case(row, now, path, run).iloc[20:]
    assert (later.charged_off - later.recovered).to_numpy() == pytest.approx(np.r_[2.0, np.full(len(later) - 1, 1000 * 0.03 / 24)], abs=0.011)


def test_break_even_is_the_first_loss_level_that_leaves_a_class_short(monkeypatch):
    """Where a pool is wiped out within months, its total loss can come down again at the highest levels."""
    r = M.rates(pool(), 1000.0, 0.012, 1)
    paid = iter([700.0, 650.0, 590.0, 560.0, 640.0])
    monkeypatch.setattr(M, "pay", lambda got, classes: {"paid": [next(paid)]})
    even, (loss, _) = M.break_even(r, CLASSES.iloc[:1], M.Scenario("Base"), levels=(0.0, 0.05, 0.1, 0.15, 0.2))
    assert loss[1] < even[0] < loss[2] and even[0] == pytest.approx(loss[1] + (650 - 600) / (650 - 590) * (loss[2] - loss[1]))


def test_a_lender_with_few_deals_borrows_its_groups_pace():
    rows = [SimpleNamespace(deal=f"d{i}", lender="big" if i < 3 else "small", credit_group="prime", ended=True, pool_left=0.1 if i < 3 else 0.3) for i in range(4)]
    past = {r.deal: pool().assign(age=lambda d: d.month) for r in rows}
    past["d3"]["payoffs"] *= 2
    run = M.run_off(pd.DataFrame([vars(r) for r in rows]), past)
    assert run.of(rows[0], "payoffs")[10] == pytest.approx(0.02) and run.of(rows[3], "payoffs")[10] == pytest.approx(0.025)
    assert run.one(run.left, rows[0], M.CALL) == 0.1 and run.one(run.left, rows[3], M.CALL) == 0.1          # the group's middle deal
