"""Forecasts for deals still open: what the loss table may use, how paths are read, and the settings."""
from __future__ import annotations

import datetime as dt
import types

import numpy as np
import pandas as pd
import pytest

from alf import ahead as A
from alf import cubes
from alf import foresight as FS

FIRST = 2017 * 12                                   # January 2017
DEALS, MONTHS = 12, 48
RATE = np.array([0.002, 0.01, 0.05, 0.2, 0.5])      # share of a balance written off in each stretch, by lateness
BACK = 0.4


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Twelve deals of one lender, one sold every other month, whose balances lose exactly RATE in every stretch."""
    monkeypatch.setattr(cubes, "OUT", tmp_path)
    for module, name in ((A.D, "DEAL_MONTHS"), (A.L, "FILES")):
        monkeypatch.setattr(module, name, tmp_path / name)
        (tmp_path / name).mkdir()
    table, book = [], {}
    for i in range(DEALS):
        name, first = f"lender-2017-{i}", FIRST + 2 * i
        late, ahead = [], []
        for m in range(MONTHS + 1):
            for bucket, balance in enumerate((100e6, 10e6, 5e6, 2e6, 1e6)):
                balance *= 1 - m / 60
                late.append((m, 3, bucket, 1000, round(balance * 100), 0, 0))
                if m % cubes.EVERY == 0:
                    for j, end in enumerate(cubes.STRETCHES):
                        if m + end <= MONTHS:
                            ahead.append((m, 3, bucket, j, round(balance * RATE[bucket] * 100), round(balance * RATE[bucket] * BACK * 100)))
        for folder, rows, names in (("late", late, ["month", "score_band", "bucket", "loans", "balance", "chargeoff", "recovery"]),
                                    ("ahead", ahead, ["start", "score_band", "bucket", "stretch", "chargeoff", "recovery"])):
            (tmp_path / folder).mkdir(exist_ok=True)
            pd.DataFrame(rows, columns=names).to_parquet(tmp_path / folder / f"{name}.parquet")
        table.append({"deal": name, "lender": "lender", "credit_group": "subprime", "pool": 118e6, "first_period": first, "first_months": 1, "recovery_scale": 1.0})
        age = np.arange(1, MONTHS + 1)
        filed = np.array([np.datetime64(dt.date((first + a) // 12, (first + a) % 12 + 1, 15)) for a in age - 1 + 0], "datetime64[D]") + np.timedelta64(31, "D")
        pd.DataFrame({"period": first + age - 1, "recovered": np.nan}).to_parquet(tmp_path / "DEAL_MONTHS" / f"{name}.parquet")
        pd.DataFrame({"period": first + age - 1, "filed": filed.astype(object), "role": "month"}).to_parquet(tmp_path / "FILES" / f"{name}.parquet")
        book[name] = FS.Deal(name, "lender", "subprime", dt.date(first // 12, first % 12 + 1, 1), dt.date(first // 12, first % 12 + 1, 1), 118e6, False, age,
                             age * 0.002, age * 0.004, age * 0.002, filed, None)
    monkeypatch.setattr(FS, "load", lambda deals: book)
    return types.SimpleNamespace(deals=pd.DataFrame(table), book=book, folder=tmp_path)


def test_the_table_finds_the_loss_rates_that_made_the_data(world):
    h = A.load(world.deals)
    t = A.fit(h, dt.date(2033, 9, 1), 999)
    for bucket, rate in enumerate(RATE):
        assert t.loss[0, 4, bucket, 0, 0] == pytest.approx(rate, rel=1e-3) and t.back[0, 4, bucket, 0, 0] == pytest.approx(rate * BACK, rel=1e-3)
    s = A.state(h, np.array([0]), np.array([0]))
    want = np.dot([100e6, 10e6, 5e6, 2e6, 1e6], RATE) * (1 - BACK)
    assert A.expected(t, s)[0, :4] == pytest.approx([0, want, 2 * want, 3 * want], rel=2e-3)


def test_nothing_after_the_day_moves_the_table_or_a_forecast(world):
    """Every loss that was not public yet is multiplied by nine, and nothing may change."""
    day = dt.date(2019, 7, 1)
    h = A.load(world.deals)
    world.book.update({n: FS.Deal(**d.__dict__) for n, d in world.book.items()})
    changed = A.load(world.deals)
    last = A.last_public(h, day)
    later = (changed.first_period[changed.start_deal] + changed.start_month - 1)[:, None] + A.ENDS[1:] > last[changed.start_deal][:, None]
    changed.lost[later[changed.starts.row]] *= 9
    changed.back[later[changed.starts.row]] *= 9
    a, b = A.fit(h, day, 48), A.fit(changed, day, 48)
    assert np.array_equal(a.loss, b.loss) and np.array_equal(a.back, b.back) and np.array_equal(a.late_back, b.late_back)
    for name, d in list(changed.book.items()):
        unseen = d.filed > np.datetime64(day)
        changed.book[name] = FS.Deal(**{**d.__dict__, "net": np.where(unseen, d.net * 9, d.net)})
    now, now_changed = A.on(h, day), A.on(changed, day)
    pd.testing.assert_frame_equal(now, now_changed)
    for x, y in zip(A.paths(h, day, 48, now), A.paths(changed, day, 48, now)):
        assert np.array_equal(x, y)
    assert np.array_equal(A.developed(h, day, now, 12), A.developed(changed, day, now, 12), equal_nan=True)


def test_a_path_is_read_between_the_ends_of_its_stretches():
    path = np.array([[0, 3, 6, 12, 12, 12, 12, 12.0]])
    assert [A.at(path, m)[0] for m in (0, 1, 3, 4.5, 9, 12, 60, 80)] == [0, 1, 3, 4.5, 9, 12, 12, 12]


def test_ratios_are_pulled_toward_one():
    now = pd.DataFrame({"net": [0.05]})
    go = lambda w, v: A.combine(now, np.array([100.0]), np.array([[0, 4.0]]), np.array([1.5]), np.array([3.0]), w, v)[0, 1]
    assert go(0, 0) == pytest.approx(0.09) and go(1, 0) == pytest.approx(0.05 + 0.04 * 1.5) and go(1, 1) == pytest.approx(0.05 + 0.04 * 3)
    assert go(0.5, 0.5) == pytest.approx(0.05 + 0.04 * 1.25 * (1 + 0.5 * (3 / 1.25 - 1)))
    assert A.ratio(np.array([50.0]), np.array([1.0])) == 4.0 and A.ratio(np.array([1.0]), np.array([0.0])) == 1.0


def test_reports_are_due_in_the_middle_of_the_next_month():
    assert A.due(dt.date(2024, 1, 1)) == A.period_of(dt.date(2023, 11, 1)) and A.due(dt.date(2024, 1, 25)) == A.period_of(dt.date(2023, 12, 1))


def test_a_month_counts_from_the_day_its_own_filings_came_out(world):
    """One deal's report for May comes out in July, and another's loan file does. Neither month is known on July 1."""
    day, may = dt.date(2019, 7, 1), 2019 * 12 + 4
    late_report, late_file, plain = "lender-2017-1", "lender-2017-4", "lender-2017-7"                                     # a stretch of each one ends in May
    alone = lambda name, day: A.fit(A.load(world.deals[world.deals.deal == name]), day, 999)
    a_month_earlier = {n: alone(n, dt.date(2019, 6, 1)) for n in (late_report, late_file)}
    d, path = world.book[late_report], world.folder / "FILES" / f"{late_file}.parquet"
    d.filed[d.age == may - FIRST - 1] = np.datetime64("2019-07-03")
    t = pd.read_parquet(path)
    t.loc[t.period == may, "filed"] = dt.date(2019, 7, 9)
    t.to_parquet(path)
    h = A.load(world.deals)
    last = lambda day: dict(zip(h.names, A.last_public(h, day)))
    assert [last(day)[n] for n in (late_report, late_file, plain)] == [may - 1, may - 1, may] and last(dt.date(2019, 7, 10))[late_file] == may
    assert A.on(h, day).set_index("name").age[[late_report, late_file, plain]].tolist() == [26, 20, 15]
    place = np.array([h.names.index(n) for n in (late_report, late_file, plain)])
    assert A.lately(h, day, place, may - A.YEAR - h.first_period[place] + 1).tolist() == [False, False, True]
    for name, then in a_month_earlier.items():                                                                              # nothing more is known about it than on June 1
        assert np.array_equal(alone(name, day).held, then.held) and np.array_equal(alone(name, day).loss, then.loss)
    assert alone(plain, day).held.sum() > alone(plain, dt.date(2019, 6, 1)).held.sum()


def test_a_deal_that_has_ended_has_nothing_more_to_lose(world):
    """Its last figures stand, so a stretch that would run past its end is over once the calendar gets there."""
    world.book["lender-2017-0"].ended = True
    h = A.load(world.deals)
    before, after = dt.date(2020, 11, 1), dt.date(2022, 7, 1)
    assert A.last_public(h, after)[:2].tolist() == [A.due(after), FIRST + 2 + MONTHS - 1]
    assert A.last_public(h, before)[0] == A.due(before) == FIRST + 44                                 # still reporting then


def test_recoveries_are_brought_to_the_reports_with_what_they_had_said_by_the_day(world):
    """The first deal's reports show twice what its loan files do for two years, and the same after that."""
    name, first = "lender-2017-0", FIRST
    late, told = world.folder / "late" / f"{name}.parquet", world.folder / "DEAL_MONTHS" / f"{name}.parquet"
    cube, months = pd.read_parquet(late), np.arange(1, MONTHS + 1)
    cube.loc[cube.bucket == 0, "recovery"] = 100_00
    cube.to_parquet(late)
    pd.DataFrame({"period": first + months - 1, "recovered": np.where(months <= 24, 200.0, 100.0)}).to_parquet(told)
    h = A.load(world.deals)
    scale = A.scales(h, dt.date(2019, 2, 1)), A.scales(h, dt.date(2021, 7, 1))
    assert scale[0][0] == pytest.approx(2.0) and scale[1][0] == pytest.approx((24 * 200 + 24 * 100) / (48 * 100)) and scale[0][1] == 1.0
    only = A.load(world.deals[world.deals.deal == name])
    early = A.fit(only, dt.date(2019, 2, 1), 999)
    assert early.back[0, 4, 4, 0, 0] == pytest.approx(2 * RATE[4] * BACK, rel=2e-2)


# ------------------------------------------------------------------------------- the range around a forecast
JANUARY, JULY = dt.date(2020, 1, 1), dt.date(2020, 7, 1)


def past(day, age, shift, deals=40, months=12):
    """Forty forecasts of 4 points still to come. Each deal's losses miss by up to a tenth of that, plus a shift they share."""
    misses = shift + (np.arange(deals) - (deals - 1) / 2) / (5 * deals)
    return pd.DataFrame({"day": day, "deal": [f"deal-{i}" for i in range(deals)], "months": months, "age": age, "net": 0.01, "forecast": 0.05, "actual": 0.05 + misses * (0.04 + A.FLOOR)})


def test_how_far_forecasts_fell_short_is_a_share_of_the_losses_still_to_come():
    """Two deals had lost 2% and 3%. They were forecast to reach 3% and 4%, and reached 4% and 6%: 2 points forecast and 5 that came."""
    some = pd.DataFrame(dict(net=[0.02, 0.03], forecast=[0.03, 0.04], actual=[0.04, 0.06]))
    assert A.short_by(some) == pytest.approx(1 - 2 / 5) and A.short_by(some.assign(forecast=some.actual + 0.01)) == pytest.approx(-0.4)


def test_a_range_is_as_wide_as_the_worst_past_date():
    """Deals miss together, so the date on which they all ran half as high again sets the top and the other date the bottom."""
    calm, bad = past(JANUARY, 20, 0.0), past(JULY, 20, 0.5)
    low, high = A.spread(pd.concat([calm, bad]))[12][1]
    edge = np.quantile((np.arange(40) - 19.5) / 200, 0.9)
    assert (low, high) == (pytest.approx(-edge), pytest.approx(0.5 + edge))


def test_deals_in_their_first_year_have_a_range_of_their_own():
    got = A.spread(pd.concat([past(JANUARY, 5, 0.8), past(JANUARY, 30, -0.3)]))[12]
    assert got[0][0] > 0.7 and got[1][1] < -0.2


def test_a_date_with_few_deals_of_an_age_does_not_set_the_range():
    few = past(JULY, 5, 3.0, deals=10)
    got = A.spread(pd.concat([past(JANUARY, 5, 0.1), past(JANUARY, 30, 0.1), few]))[12]
    assert got[0][1] < 0.3
    only = A.spread(pd.concat([past(JANUARY, 30, 0.1), few]))[12]                # no date has enough young deals, so deals of any age count
    assert only[0] == A.spread(pd.concat([past(JANUARY, 30, 0.1), few]).assign(age=30))[12][1]


def test_the_top_of_a_range_never_falls_further_out():
    """A loss already taken seldom comes back, and the last forecasts to come due are of old deals with little left to miss."""
    now = pd.DataFrame({"deal": [0], "name": ["deal"], "age": [6], "month": [6], "net": [0.02], "balance": [1.0]})
    h = types.SimpleNamespace(pool=np.array([1.0]), lender=np.array(["lender"]), group=np.array([0]), names=["deal"], book={})
    ahead_ = np.array([[0, 0.01, 0.02, 0.04, 0.05, 0.06, 0.065, 0.07]])
    ranges = {"12": [[-0.4, 0.9], [-0.9, 0.1]], "24": [[-0.5, 1.5], [-0.9, 0.1]], "60": [[-0.6, 0.9], [-0.9, 0.1]]}
    r = A.laid_out(h, JULY, now, ahead_, np.ones(1), np.ones(1), {"lender": 0, "deal": 0}, ranges).iloc[0]
    assert r.high_12 == pytest.approx(0.06 + 0.041 * 0.9) and r.high_24 == pytest.approx(0.08 + 0.061 * 1.5)
    assert r.high_60 == r.high_24 > 0.09 + 0.071 * 0.9 and r.low_60 == pytest.approx(0.09 - 0.071 * 0.6)
    young = A.laid_out(h, JULY, now.assign(net=0.0001), ahead_ / 100, np.ones(1), np.ones(1), {"lender": 0, "deal": 0}, {k: [[-0.9, 1], [-0.9, 1]] for k in ranges}).iloc[0]
    assert young.low_60 == 0                                                     # a pool can't have lost less than nothing


def test_a_range_is_tried_with_only_what_was_known_that_day(world):
    """Losses reported after the day are multiplied by nine. The range drawn that day may not move."""
    h, day = A.load(world.deals), dt.date(2019, 7, 1)
    rows = pd.concat([pd.DataFrame({"day": dt.date(2018, 1, 1), "deal": [n for n in h.names for _ in A.LOOK], "months": [m for _ in h.names for m in A.LOOK], "age": 6, "net": 0.012,
                                    "forecast": 0.03 + np.arange(DEALS * 3) / 9000, "actual": np.nan})])
    known = A.known(h, rows, day)
    assert set(known.months) == {12} and len(known) == sum(d.filed[17] <= np.datetime64(day) for d in h.book.values()) > 5
    for name, d in list(h.book.items()):
        h.book[name] = FS.Deal(**{**d.__dict__, "net": np.where(d.filed > np.datetime64(day), d.net * 9, d.net)})
    pd.testing.assert_frame_equal(known, A.known(h, rows, day))
    assert A.spread(known) == A.spread(A.known(h, rows, day))


def test_how_often_a_range_held_is_counted_on_later_dates(world):
    """Drawn from a calm date, the range misses every deal of a date on which all of them ran far above it."""
    h = A.load(world.deals)
    first = pd.DataFrame({"day": dt.date(2018, 1, 1), "deal": h.names, "months": 12, "age": 6, "net": 0.012, "forecast": 0.036 + np.linspace(-0.001, 0.001, DEALS), "actual": 0.036})
    later = lambda actual: first.assign(day=dt.date(2019, 7, 1), age=20, net=0.04, forecast=0.064, actual=actual)
    assert A.held(h, pd.concat([first, later(0.064)]), [dt.date(2019, 7, 1)])[12] == {"forecasts": DEALS, "held": 1.0, "above": 0.0}
    assert A.held(h, pd.concat([first, later(0.09)]), [dt.date(2019, 7, 1)])[12] == {"forecasts": DEALS, "held": 0.0, "above": 1.0}
