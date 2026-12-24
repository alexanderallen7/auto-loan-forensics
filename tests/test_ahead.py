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
        book[name] = FS.Deal(name, "lender", "subprime", dt.date(first // 12, first % 12 + 1, 1), dt.date(first // 12, first % 12 + 1, 1), 118e6, False, age,
                             age * 0.002, age * 0.004, age * 0.002, filed, None)
    monkeypatch.setattr(FS, "load", lambda deals: book)
    return types.SimpleNamespace(deals=pd.DataFrame(table), book=book)


def test_the_table_finds_the_loss_rates_that_made_the_data(world):
    h = A.load(world.deals)
    t = A.fit(h, FIRST + 200, 999)
    for bucket, rate in enumerate(RATE):
        assert t.loss[0, 4, bucket, 0, 0] == pytest.approx(rate, rel=1e-3) and t.back[0, 4, bucket, 0, 0] == pytest.approx(rate * BACK, rel=1e-3)
    s = A.state(h, np.array([0]), np.array([0]))
    want = np.dot([100e6, 10e6, 5e6, 2e6, 1e6], RATE) * (1 - BACK)
    assert A.expected(t, s)[0, :4] == pytest.approx([0, want, 2 * want, 3 * want], rel=2e-3)


def test_nothing_after_the_day_moves_the_table_or_a_forecast(world):
    """Every loss that was not public yet is multiplied by nine, and nothing may change."""
    day = dt.date(2019, 7, 1)
    h, changed = A.load(world.deals), A.load(world.deals)
    period = A.last_public(day)
    later = (changed.first_period[changed.start_deal] + changed.start_month - 1)[:, None] + A.ENDS[1:] > period
    changed.lost[later[changed.starts.row]] *= 9
    changed.back[later[changed.starts.row]] *= 9
    a, b = A.fit(h, period, 48), A.fit(changed, period, 48)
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


def test_reports_come_out_in_the_middle_of_the_next_month():
    assert A.last_public(dt.date(2024, 1, 1)) == A.period_of(dt.date(2023, 11, 1)) and A.last_public(dt.date(2024, 1, 25)) == A.period_of(dt.date(2023, 12, 1))
