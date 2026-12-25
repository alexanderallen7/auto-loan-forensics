"""The small files the weekly job works from: no small group in them, no balance lost, and the same forecasts as the full method."""
from __future__ import annotations

import datetime as dt
import types

import numpy as np
import pandas as pd
import pytest

from alf import ahead as A
from alf import live

from test_ahead import FIRST, MONTHS, world  # noqa: F401

DAY = dt.date(2019, 7, 1)
READ_ON = dt.date(2019, 6, 28)
STUDY = {"settings": {"window": 48, "lender": 1.0, "deal": 0.75}, "spread": {k: [[-0.4, 0.5], [-0.5, 0.6]] for k in ("12", "24", "60")}}


def mid_month(period: int) -> dt.date:
    """The 15th of the month after a month, when its filings come in."""
    return dt.date((period + 1) // 12, (period + 1) % 12 + 1, 15)


@pytest.fixture
def small(world, tmp_path):
    """The invented deals of test_ahead, with the lists of filings the export takes from the lake, and the files it wrote."""
    deals = world.deals.assign(cik=range(100, 100 + len(world.deals)), ended=False, last_filed=dt.date(2022, 12, 31))
    h = A.load(deals)
    months, files, filings = [], [], []
    for r in deals.itertuples():
        for m in range(1, MONTHS + 1):
            period = r.first_period + m - 1
            filed = mid_month(period)
            months.append({"deal": r.deal, "month": live.month_text(period), "filed": str(filed), "balance_left_usd": str(118_000_000 - m), "charged_off_usd": "472000", "recovered_usd": "236000",
                           "net_loss_to_date_usd": str(m * 236_000), "sec_accession": f"report-{r.deal}-{m}"})
            if filed <= DAY:
                files.append({"deal": r.deal, "period": period, "filed": filed, "accession": f"loans-{r.deal}-{m}", "sha256": "ab", "open_loans": 5000, "balance": 118e6, "late_60": 3e6, "charged_off": 472_000.0})
                filings.append({"deal": r.deal, "form": "ABS-EE", "filed": filed, "accession": f"loans-{r.deal}-{m}"})
    path = tmp_path / "deal_months.csv"
    live.write_rows(path, live.MONTH_COLUMNS, months)
    live.export(h, deals, STUDY, DAY, pd.DataFrame(files), pd.DataFrame(filings), READ_ON, tmp_path / "live", path)
    return types.SimpleNamespace(h=h, deals=deals, book=world.book, folder=tmp_path / "live", months=path, read=lambda: live.read(tmp_path / "live", path))


# ------------------------------------------------------------------------------------------ cells
def test_a_cell_never_holds_fewer_than_30_loans_and_no_balance_is_lost():
    rng = np.random.default_rng(7)
    seen = 0
    for size in (0.2, 1, 5, 60):
        for _ in range(80):
            loans = rng.poisson(size * rng.random((A.BANDS, 1)) * np.array([60, 6, 2, 1, 1])).astype(float)
            balance = loans * rng.uniform(4e3, 3e4, loans.shape)
            got = live.cells(loans, balance)
            if loans.sum() < 30:
                assert got == []
                continue
            seen += len(got)
            assert min(c.loans for c in got) >= 30
            assert sum(c.loans for c in got) == loans.sum() and sum(c.balance for c in got) == pytest.approx(balance.sum())
    assert seen > 1000


def test_groups_that_are_large_enough_are_left_alone():
    loans = np.zeros((A.BANDS, A.BUCKETS))
    loans[3, 0], loans[7, 0], loans[3, 4] = 100, 30, 45
    got = {(c.score_from, c.score_to, c.late_from, c.late_to, c.loans) for c in live.cells(loans, loans * 1000)}
    assert got == {(3, 3, 0, 0, 100), (7, 7, 0, 0, 30), (3, 3, 4, 4, 45)}


def test_a_small_kind_of_lateness_is_counted_with_the_next_better_one():
    loans = np.zeros((A.BANDS, A.BUCKETS))
    loans[3, 0], loans[3, 3], loans[3, 4] = 100, 25, 10
    got = live.cells(loans, loans * 1000)
    assert [(c.late_from, c.late_to, c.loans) for c in got] == [(3, 4, 35), (0, 0, 100)]


def test_a_few_loans_that_are_later_count_as_the_large_kind_they_join():
    """At the sale a pool can have 900 loans a week late and 20 that are 40 days late. Those 900 are not priced as part of a mix."""
    loans = np.zeros((A.BANDS, A.BUCKETS))
    loans[3, 0], loans[3, 1], loans[3, 2], loans[3, 4] = 5000, 900, 20, 1
    got = live.cells(loans, loans * 1000)
    assert [(c.late_from, c.late_to, c.loans) for c in got] == [(1, 1, 921), (0, 0, 5000)]


def test_a_cell_loses_what_the_table_says_and_a_merged_one_the_average_of_its_parts():
    rng = np.random.default_rng(1)
    shape = (3, A.BANDS, A.BUCKETS, A.STAGES, A.PARTS)
    t = live.Table(rate=rng.random(shape), held=rng.random(shape) * 1e6, late_back=rng.random((3, A.STAGES, A.PARTS)), settings={}, ranges={})
    one = live.path(t, 1, 2, [live.Cell(4, 4, 3, 3, 50, 1000.0)], written=200.0)
    assert one == pytest.approx(np.r_[0, np.cumsum(t.rate[1, 4, 3, 2] * 1000 - t.late_back[1, 2] * 200)])
    two = live.path(t, 1, 2, [live.Cell(4, 5, 3, 3, 50, 1000.0)], written=0.0)
    a, b = t.held[1, 4, 3, 2], t.held[1, 5, 3, 2]
    assert two == pytest.approx(np.r_[0, np.cumsum((t.rate[1, 4, 3, 2] * a + t.rate[1, 5, 3, 2] * b) / (a + b) * 1000)])


# -------------------------------------------------------------------------------------- the files
def test_forecasts_from_the_small_files_are_the_ones_the_full_method_gives(small):
    exact = A.forecast(small.h, DAY, STUDY["settings"], STUDY["spread"]).drop(columns="month")
    got = live.current(small.read()).sort_values("deal").reset_index(drop=True)
    assert len(got) == len(exact) > 5
    same = [c for c in exact if c not in ("made", "lender")]
    pd.testing.assert_frame_equal(got[same], exact[same], check_dtype=False, rtol=1e-4, atol=2e-6)
    assert set(got.made) == {DAY}


def test_reading_and_writing_changes_nothing(small):
    before = {p.name: p.read_bytes() for p in small.folder.iterdir()}
    assert set(before) >= {"table.json", *(f"{name}.csv" for name in live.COLUMNS)}
    small.read().save()
    assert {p.name: p.read_bytes() for p in small.folder.iterdir()} == before


def test_no_file_shows_a_group_under_30_loans(small):
    store = small.read()
    assert all(int(r["loans"]) >= 30 for r in store.state) and all(not r["open_loans"] or int(r["open_loans"]) >= 30 for r in store.files)


def test_only_what_was_public_that_day_is_in_the_files(small):
    store = small.read()
    assert max(r["filed"] for r in store.files) <= str(DAY)
    newest = {r["deal"]: r["month"] for r in store.files}
    assert all(r["month"] <= newest[r["deal"]] for r in store.state + store.starts)


def test_a_year_of_charge_offs_comes_from_the_reports_and_from_the_loan_files_where_they_print_none(small):
    store = small.read()
    deal, period = "lender-2017-0", FIRST + 20
    assert live.year_off(store, deal, period) == 12 * 472_000
    for r in store.months:
        if r["deal"] == deal:
            r["charged_off_usd"] = ""
    for r in store.files:
        r["charged_off_usd"] = "1000"
    inside = [r for r in store.files if r["deal"] == deal and period - 11 <= live.period_of(r["month"]) <= period]
    assert live.year_off(store, deal, period) == 1000 * len(inside) > 0


# ---------------------------------------------------------------------------- forecasts are kept
def test_a_stored_forecast_never_changes_and_a_new_one_needs_a_new_month(small):
    store = small.read()
    before = (small.folder / "forecasts.csv").read_bytes()
    h = live.history(store)
    assert live.add_forecasts(store, live.forecast(store, h, DAY + dt.timedelta(days=5))) == []
    # A month more is reported, and the balances of that month are there.
    later = dt.date(2019, 8, 1)
    for r in small.deals.itertuples():
        for s in [s for s in store.state if s["deal"] == r.deal]:
            store.state.append(s | {"month": live.month_text(live.period_of(s["month"]) + 1)})
    new = live.add_forecasts(store, live.forecast(store, live.history(store), later))
    store.save()
    after = (small.folder / "forecasts.csv").read_bytes()
    assert after.startswith(before) and len(after) > len(before) and {r["made"] for r in new} == {"2019-08-01"}
    current = live.current(store)
    assert set(current.made) == {later} and not current.deal.duplicated().any()


def test_a_forecast_is_scored_once_its_month_is_reported(small):
    store = small.read()
    made = live.current(store).set_index("deal")
    until = lambda day: [r for r in store.months if r["filed"] <= str(day)]
    everything, store.months = store.months, until(DAY + dt.timedelta(days=60))
    assert live.scores(store, live.history(store)).empty                         # two months on, nothing is due
    store.months = [r for r in everything if r["filed"] <= "2019-10-20"]
    got = live.scores(store, live.history(store))
    assert set(got.months) == {3} and len(got) == len(made)
    row = got[got.deal == "lender-2017-3"].iloc[0]
    age = int(made.age["lender-2017-3"])
    assert row.actual == pytest.approx((age + 3) * 0.002, rel=1e-6)
    assert row.miss == pytest.approx(abs(made.at_3["lender-2017-3"] - row.actual)) and row.benchmark_miss == pytest.approx(abs(made.benchmark_3["lender-2017-3"] - row.actual))


def test_open_deals_are_counted_against_the_number_their_lender_published(small):
    """Of the open deals with a number: how many have lost more than it already, and how many are forecast to by the end."""
    store = small.read()
    now = live.current(store).set_index("deal")
    a, b, c = list(now.index[:3])
    given = {a: now.net[a] * 0.9, b: (now.net[b] + now.at_60[b]) / 2, c: now.at_60[c] * 1.5}
    assert now.at_60[b] > now.net[b]
    for r in store.deals:
        r["published_loss_share"] = live.said(given.get(r["deal"]))
    assert live.beside_published(store) == {"deals": 3, "above": 1, "above_end": 2}
    for r in store.deals:
        r["published_loss_share"] = ""
    assert live.beside_published(store) == {"deals": 0, "above": 0, "above_end": 0}


def test_a_deal_that_has_ended_has_no_current_forecast(small):
    store = small.read()
    deal = store.deals[0]["deal"]
    assert deal in set(live.current(store).deal)
    store.deals[0]["ended"] = "True"
    assert deal not in set(live.current(store).deal)


def test_a_filing_carries_the_day_the_sec_list_was_read(small):
    """The study can be run again days later from what was downloaded, and that is not a new look at the SEC."""
    assert {r["read_on"] for r in small.read().filings} == {str(READ_ON)} and small.read().table.made == str(DAY)
