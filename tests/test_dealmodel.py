"""The Python side of the Excel model: a deal's months, its scenarios, and who gets the cash."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from alf import dealmodel as M
from alf.deals import month_end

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
    _reports(tmp_path, [(30.0, 25.0, 25.0), (25.0, 15.0, None), (20.0, 16.0, 52.0)])
    return SimpleNamespace(deal="d", lender="l", credit_group="prime", first_period=JAN, first_months=1, recovery_scale=1.0, pool=1000.0, servicing_fee=0.012, ended=True, pool_left=0.0)


def test_a_deals_months_add_up_to_its_own_reports(deal):
    h = M.history(deal)
    assert (h.charged_off - h.recovered).round(2).tolist() == [25.0, 15.0, 12.0]          # the last month makes up the running total of 52
    assert h.payoffs.tolist() == [30.0, 15.0, 700.0] and h.regular.tolist() == [40.0, 80.0, 60.0]
    assert h.other.tolist() == [0.0, 0.0, 0.0] and h.closing.tolist() == [900.0, 780.0, 0.0]
    assert h.age.tolist() == [1, 2, 3] and set(h.source) == {"Reported"}


def _reports(tmp_path, rows: list[tuple], start: dt.date = dt.date(2022, 1, 1), interest: float | None = 20.0, skip: int = 0) -> None:
    """A deal's monthly reports. The first one runs from `start`, and can cover `skip` more months of the loan files."""
    lines = [dict(period=JAN + i + skip, period_start=start if i == 0 else dt.date(2022, 1 + i + skip, 1), period_end=month_end(JAN + i + skip), charged_off=a, net_loss=b, cum_net_loss=c, interest=interest if i == 0 else 18.0)
             for i, (a, b, c) in enumerate(rows)]
    pq.write_table(pa.Table.from_pylist(lines), tmp_path / "reports" / "d.parquet")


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


def test_the_first_month_runs_from_the_cutoff_date(deal, tmp_path):
    """Exeter 2022-1 was cut off on January 23 and its loan files start on February 1. $6.8 million came in between."""
    deal.pool = 1010.0
    _reports(tmp_path, [(30.0, 25.0, 25.0), (25.0, 15.0, 40.0), (20.0, 12.0, 52.0)], start=dt.date(2021, 12, 24), interest=26.0)
    first = M.history(deal).iloc[0]
    assert (first.opening, first.regular, first.payoffs, first.closing, first.other, first.interest) == (1010.0, 50.0, 30.0, 900.0, 0.0, 26.0)


def test_a_first_report_without_its_interest_goes_by_the_days_it_covers(deal, tmp_path):
    """World Omni's reports give no interest. Their first one can also cover two months of the loan files."""
    rows = [(55.0, 40.0, 40.0), (20.0, 12.0, 52.0)]
    deal.pool = 990.0                                      # cut off on January 11, and the loan file opens on the 1st
    _reports(tmp_path, rows, start=dt.date(2022, 1, 11), interest=None, skip=1)
    first = M.history(deal).iloc[0]
    assert first.opening == 990.0 and first.regular == 30.0 and first.interest == pytest.approx(20 + 38 * (49 / 59 - 1), abs=0.01)
    deal.pool = 1000.0                                     # nothing to correct when the files open on the cutoff date
    assert M.history(deal).interest.tolist() == [20.0, 18.0, 15.0]


def paid_in(*rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["month", "source", "amount"])


def test_cash_from_outside_the_loans_stands_apart_from_their_interest(deal):
    account = paid_in((1, "account", 4.0), (2, "account", 3.5), (3, "account", 3.0))
    h = M.history(deal, account)
    assert h.outside.tolist() == h.account.tolist() == [4.0, 3.5, 3.0] and h.interest.tolist() == [20.0, 18.0, 15.0]
    assert M.history(deal).outside.tolist() == [0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="2 months"):
        M.history(deal, account.iloc[:2])


def test_a_lenders_own_cash_counts_in_the_month_it_was_paid(deal):
    """Exeter's affiliate paid into five of its 2022 deals, and the reports give the dates."""
    h = M.history(deal, paid_in((2, "lender", 6.0), (2, "lender", 1.0)))
    assert h.outside.tolist() == [0.0, 7.0, 0.0] and h.account.tolist() == [0.0, 0.0, 0.0]


def pool(months: int = 40, loss: float = 0.01, left: float = 0.08) -> pd.DataFrame:
    """A made-up record: the same rates every month, bought out when little is left."""
    rows, balance = [], 1000.0
    for m in range(1, months + 1):
        line = dict(month=m, opening=balance, regular=balance * 0.025, payoffs=balance * 0.02, charged_off=balance * loss, other=balance * 0.0001, interest=balance * 0.012, outside=0.0, account=0.0, recovered=balance * loss * 0.4)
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


def test_the_lender_buys_the_rest_only_if_that_pays_every_bond():
    """The option can be used only at a price that pays the bonds off. Until then the pool runs on."""
    r = M.rates(pool(), 1000.0, 0.012, 1, 5.0)
    mild, bad = M.cash(r, M.Scenario("Base"), CLASSES), M.cash(r, M.Scenario("", 3.0, 0.5, 0.8), CLASSES)
    n = r.on_record
    assert mild["called"][n - 1] > 0 and M.pay(mild, CLASSES)["paid"][-1] >= 950.0
    below = bad["closing"] <= r.stop
    assert below[n:n + 20].all() and bad["called"][:M.MONTHS - 1].sum() == 0 and bad["closing"][M.MONTHS - 2] > 0
    assert M.cash(r, M.Scenario("", 3.0, 0.5, 0.8))["called"][:M.MONTHS - 1].sum() > 0       # with no bonds on file it is bought as before
    assert bad["net_loss"].sum() > M.cash(r, M.Scenario("", 3.0, 0.5, 0.8))["net_loss"].sum()


def test_cash_from_outside_goes_with_the_balance_and_reaches_the_bonds():
    base = pool()
    plain, helped = M.rates(base, 1000.0, 0.012, 1), M.rates(base.assign(outside=base.opening * 0.004), 1000.0, 0.012, 1)
    got = M.cash(helped, M.Scenario("Base"))
    assert got["outside"].sum() == pytest.approx(base.opening.sum() * 0.004)
    assert got["cash"].sum() - M.cash(plain, M.Scenario("Base"))["cash"].sum() == pytest.approx(got["outside"].sum())
    assert got["interest"].sum() == pytest.approx(base.interest.sum())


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
    for i, value in enumerate(got[:-1]):
        assert value == pytest.approx(M.break_even_exactly(r, i, CLASSES, scenario), abs=0.001)
    assert -0.002 < got[-1] - M.break_even_exactly(r, 2, CLASSES, scenario) <= 1e-9        # the lowest is a loss that still pays it
    big = pd.DataFrame({"class": ["A"], "original": [5000.0], "rate": [0.03]})             # never covered
    assert np.isnan(M.break_even(r, big, scenario)[0][0]) and np.isnan(M.break_even_exactly(r, 0, big, scenario))


def test_an_open_deal_follows_its_forecast_and_ends_where_the_lender_buys_the_rest():
    ended = [SimpleNamespace(deal=f"old{i}", lender="l", credit_group="prime", ended=True, pool_left=0.08, first_months=1) for i in range(3)]
    past = {r.deal: pool().assign(age=lambda d: d.month, period=lambda d: JAN + d.month, source="Reported") for r in ended}
    now = pool().iloc[:20].assign(age=lambda d: d.month, period=lambda d: JAN + d.month, source="Reported")
    row = SimpleNamespace(deal="new", lender="l", credit_group="prime", ended=False, pool_left=None, pool=1000.0, age=20)
    run = M.run_off(pd.DataFrame([vars(r) for r in ended]), past)
    path = {"net": 0.07, "age": 20} | {f"at_{m}": 0.07 + 0.03 * min(m, 24) / 24 for m in M.FORECAST_ENDS[1:]}
    base = M.base_case(row, now, path, run)
    ahead = base[base.source == "Forecast"]
    assert base.month.tolist() == list(range(1, len(base) + 1)) and ahead.opening.iloc[0] == pytest.approx(now.closing.iloc[-1], abs=0.01)
    assert (ahead.charged_off - ahead.recovered).to_numpy() == pytest.approx(np.full(len(ahead), 1000 * 0.03 / 24), abs=0.011)
    assert ahead.closing.iloc[-1] <= 80 < ahead.closing.iloc[-2] and (ahead.opening - ahead.regular - ahead.payoffs - ahead.charged_off - ahead.other - ahead.closing).abs().max() < 0.005
    assert M.base_case(SimpleNamespace(ended=True), now, path, run) is now
    row.age = 21                                           # a loan file that is a month ahead of the reports moves nothing
    assert M.base_case(row, now, path, run).equals(base)
    with pytest.raises(ValueError, match="month 21"):      # a forecast made from another month than the last report would be a month off
        M.base_case(row, now, path | {"age": 21}, run)


def test_the_supplement_ahead_keeps_the_deals_own_pace():
    """A first report that covers two months pays in more than twice as much, so it says nothing about later months.
    Nor does what the lender put in itself."""
    share = np.array([0.0088, *np.full(39, 0.0030)])
    ended = [SimpleNamespace(deal=f"old{i}", lender="l", credit_group="prime", ended=True, pool_left=0.08, first_months=2) for i in range(3)]
    record = lambda s: pool().assign(age=lambda d: d.month, period=lambda d: JAN + d.month, source="Reported", account=lambda d: d.opening * s[:len(d)], outside=lambda d: d.account + np.where(d.month == months, 50.0, 0.0))
    months = 0
    run = M.run_off(pd.DataFrame([vars(r) for r in ended]), {r.deal: record(share) for r in ended})
    row = SimpleNamespace(deal="new", lender="l", credit_group="prime", ended=False, pool_left=None, pool=1000.0, first_months=2)
    for months, own, ahead in ((20, share * 1.5, 0.0045), (1, share * 0.5, 0.0015)):
        path = {"net": 0.05, "age": months} | {f"at_{m}": 0.05 + 0.03 * min(m, 24) / 24 for m in M.FORECAST_ENDS[1:]}
        base = M.base_case(row, record(own).iloc[:months], path, run)
        later = base[base.source == "Forecast"]
        assert (later.outside / later.opening).to_numpy() == pytest.approx(np.full(len(later), ahead), abs=1e-4)
        assert (later.account == later.outside).all()


def test_break_even_is_the_first_loss_level_that_leaves_a_class_short(monkeypatch):
    """Where a pool is wiped out within months, its total loss can come down again at the highest levels."""
    two = pd.DataFrame({"class": ["A", "B"], "original": [600.0, 80.0], "rate": [0.03, 0.04]})
    paid = {1: [0.0], 5: [700.0, 650.0, 590.0, 560.0, 640.0], 9: [695.0, 690.0, 685.0, 679.0, 675.0, 670.0, 665.0, 660.0, 655.0]}
    monkeypatch.setattr(M, "ends", lambda r, losses, s, classes, keep=None: (np.array(losses), np.array(paid[len(losses)])))      # a level of 5% loses 5%
    even, (loss, _) = M.break_even(None, two, M.Scenario("Base"), levels=(0.0, 0.05, 0.1, 0.15, 0.2))
    assert even[0] == pytest.approx(0.05 + (650 - 600) / (650 - 590) * 0.05)
    assert even[1] == pytest.approx(0.015)                # B needs 680, and the third of nine steps between the first two levels is the last to pay it


@pytest.mark.parametrize("keep", [None, np.full(M.MONTHS, 0.08)], ids=["simple order", "with a cushion"])
def test_many_loss_levels_at_once_give_what_one_at_a_time_does(keep):
    r = M.rates(pool().assign(outside=lambda d: d.opening * 0.001), 1000.0, 0.012, 2, 5.0)
    losses = [0.0, 0.5, 1.0, 1.7, 2.5, 4.0, 90.0]
    for s in M.SCENARIOS:
        loss, paid = M.ends(r, losses, s, CLASSES, keep)
        for i, x in enumerate(losses):
            got = M.cash(r, M.Scenario("", x, s.haircut, s.payoffs), CLASSES, keep)
            assert loss[i] == pytest.approx(got["net_loss"].sum() / 1000) and paid[i] == pytest.approx(M.pay(got, CLASSES, keep)["paid"][-1])


def test_a_cushion_lets_cash_go_to_the_lender_while_bonds_are_owed():
    """Real deals stop paying the bonds down faster than the loans once the cushion is as large as it has to be."""
    r, keep = M.rates(pool(), 1000.0, 0.012, 1), np.full(M.MONTHS, 0.10)
    free, held = M.cash(r, M.Scenario("Base"), CLASSES), M.cash(r, M.Scenario("Base"), CLASSES, keep)
    a, b = M.pay(free, CLASSES)["owed"].sum(axis=1), M.pay(held, CLASSES, keep)["owed"].sum(axis=1)
    still = held["closing"] > 0
    share = 1 - b[still] / held["closing"][still]
    assert share.max() == pytest.approx(0.10) and share[-1] == pytest.approx(0.10) and share[0] < 0.10 and a[20] < b[20] and b[-1] == 0
    plain, lower = M.break_even(r, CLASSES, M.Scenario("Base"))[0], M.break_even(r, CLASSES, M.Scenario("Base"), keep=keep / 2)[0]
    assert (lower <= plain + 1e-9).all() and lower[-1] < plain[-1]                        # cash that has left can't cover a later loss


def test_the_cushion_is_what_the_trusts_reports_leave_between_loans_and_bonds():
    base = pd.DataFrame({"month": [1, 2, 3, 4, 5], "closing": [900.0, 800.0, 700.0, 600.0, 500.0], "source": ["Reported"] * 4 + ["Forecast"]})
    keep = M.cushion(base, {1: 855.0, 3: 595.0, 4: 480.0})
    assert keep[:4].tolist() == pytest.approx([0.05, 0.10, 0.15, 0.20]) and (keep[4:] == keep[3]).all() and len(keep) == M.MONTHS      # month 2 can't be read
    assert M.cushion(base, {4: 0.0}) is None


def test_a_lender_with_few_deals_borrows_its_groups_pace():
    rows = [SimpleNamespace(deal=f"d{i}", lender="big" if i < 3 else "small", credit_group="prime", ended=True, pool_left=0.1 if i < 3 else 0.3, first_months=1) for i in range(4)]
    past = {r.deal: pool().assign(age=lambda d: d.month) for r in rows}
    past["d3"]["payoffs"] *= 2
    run = M.run_off(pd.DataFrame([vars(r) for r in rows]), past)
    assert run.of(rows[0], "payoffs")[10] == pytest.approx(0.02) and run.of(rows[3], "payoffs")[10] == pytest.approx(0.025)
    assert run.one(run.left, rows[0], M.CALL) == 0.1 and run.one(run.left, rows[3], M.CALL) == 0.1          # the group's middle deal
