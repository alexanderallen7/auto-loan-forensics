"""The four loss forecasts, on made-up deals: what each may use, and how the comparison adds up."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from alf import foresight as FS
from alf.results import Results


def deal(name: str, sold: dt.date, months: int, per_month: float = 0.002, curve: float | None = 0.004, lender: str = "a", ended: bool = False, group: str = "subprime") -> FS.Deal:
    """Losses build up at a steady rate, and each month's report is filed 15 days after the month ends."""
    age = np.arange(1, months + 1)
    filed = np.array([np.datetime64(sold) + np.timedelta64(int(30.4 * a + 15), "D") for a in age], "datetime64[D]")
    told = None if curve is None else np.minimum(np.arange(FS.LONGEST + 1), 48) * curve
    return FS.Deal(name, lender, group, sold, sold - dt.timedelta(days=20), 1e9, ended, age, age * per_month, age * per_month * 2, age * per_month, filed, told)


def book(*deals: FS.Deal) -> dict[str, FS.Deal]:
    return {d.deal: d for d in deals}


def test_a_result_is_known_only_once_its_report_is_filed():
    d = deal("x", dt.date(2018, 1, 1), 30)
    assert d.at(24) == pytest.approx(0.048) and d.at(24, dt.date(2020, 1, 1)) is None and d.at(24, dt.date(2020, 1, 20)) == pytest.approx(0.048)
    assert d.seen(dt.date(2020, 1, 1)) == 23 and d.at(36) is None
    over = deal("y", dt.date(2018, 1, 1), 30, ended=True)
    assert over.at(36) == pytest.approx(0.06) and over.at(36, dt.date(2020, 1, 1)) is None          # it was still open then


def test_the_correction_uses_the_last_four_deals_with_a_year_of_results():
    sold = [dt.date(2017, 1 + 2 * i, 1) for i in range(5)]
    old = [deal(f"a{i}", s, 60, per_month=0.001 * (i + 1)) for i, s in enumerate(sold)]
    young, other = deal("young", dt.date(2019, 6, 1), 40, per_month=1.0), deal("other", dt.date(2017, 2, 1), 60, per_month=1.0, lender="b")
    test = deal("test", dt.date(2020, 1, 1), 40)
    ratio, used = FS.correction(book(*old, young, other, test), test)
    assert used == ["a4", "a3", "a2", "a1"]
    ages = [d.seen(test.sold) for d in old[1:]]
    assert ratio == pytest.approx(sum(a * 0.001 * (i + 2) for i, a in enumerate(ages)) / sum(a * 0.004 for a in ages))
    assert FS.correction(book(test, other), test) == (1.0, [])                                       # no record: the published number stands


def test_the_lenders_record_is_carried_forward_only_when_too_few_got_there():
    old = [deal(f"a{i}", dt.date(2016, 1 + i, 1), 60, per_month=0.001 * (i + 1)) for i in range(3)]
    test = deal("test", dt.date(2020, 1, 1), 40)
    timing = test.curve / test.curve[-1]
    got, used = FS.record(book(*old, test), test, 24, timing)
    assert got == pytest.approx(0.024 * 2) and used == ["a2", "a1", "a0"]
    late = [deal("l0", dt.date(2018, 9, 1), 60, per_month=0.003), deal("l1", dt.date(2019, 6, 1), 60, per_month=0.5)]
    got, used = FS.record(book(*late, test), test, 24, timing)
    age = late[0].seen(test.sold)
    assert used == ["l0"] and 12 <= age < 24 and got == pytest.approx(0.003 * age * 24 / age)          # carried on the curve's own timing
    assert FS.record(book(test), test, 24, timing) == (None, [])


def test_recoveries_come_from_the_same_lender_first():
    own, sister = deal("a0", dt.date(2017, 1, 1), 60), deal("b0", dt.date(2017, 1, 1), 60, lender="b")
    own.back = own.gross * 0.3
    test = deal("test", dt.date(2020, 1, 1), 40)
    assert FS.recovery_rate(book(own, sister, test), test, test.sold) == pytest.approx(0.3)
    assert FS.recovery_rate(book(sister, test), test, test.sold) == pytest.approx(0.5)


def test_carmax_timing_starts_at_the_closing():
    row = {"published": True, "curve": [0.001 * k for k in range(1, 49)], "lender": "ford"}
    cutoff, sold = dt.date(2021, 12, 31), dt.date(2022, 1, 30)
    plain, later = FS.published_curve(row, cutoff, sold), FS.published_curve({**row, "lender": "carmax"}, cutoff, sold)
    assert plain[24] == pytest.approx(0.024) and later[24] == pytest.approx(0.024 - 0.001 * 30 / 30.4375) and later[-1] == pytest.approx(0.048)
    assert FS.published_curve({**row, "published": False}, cutoff, sold) is None


def test_an_update_moves_between_the_plan_and_the_deals_own_pace():
    curve = np.arange(97) * 0.004
    assert FS.updated(curve, 0.048, 6, 24, 0.0) == pytest.approx(0.048 + 18 * 0.004)
    assert FS.updated(curve, 0.048, 6, 24, 1.0) == pytest.approx(0.048 * 4)
    assert FS.updated(curve, 0.048, 6, 24, 0.5) == pytest.approx(0.048 + 18 * 0.004 * 1.5)


def test_losses_against_the_published_number_with_and_without_buybacks(tmp_path):
    """Six finished deals lose 90% of what was published. In two, loans worth another 2% of the pool were bought
    back after they had been charged off, which the running total leaves out."""
    deals = [deal(f"d{i}", dt.date(2018, 1 + i, 1), 48, per_month=0.0036, ended=True) for i in range(6)]
    table = pd.DataFrame({"deal": [d.deal for d in deals], "lender_name": "A", "pool": 1e9, "bought_after_loss": [2e7, 2e7, 0, 0, 0, 0]})
    out = FS.against_published(Results(tmp_path / "r.json"), book(*deals), table)["end"]
    assert out["deals"] == 6 and out["above"] == 0 and out["median"] == pytest.approx(0.9)
    assert out["buybacks"] == {"deals": 2, "median": pytest.approx(0.9), "above": 2}           # 17.28% + 2% against 19.2%


def rows(misses: dict[str, float], n: int = 40) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    actual = rng.uniform(0.02, 0.1, n)
    return pd.DataFrame({"deal": [f"d{i}" for i in range(n)], "lender": [f"l{i % 5}" for i in range(n)], "quarter": [f"q{i % 8}" for i in range(n)], "actual": actual,
                         **{k: actual + m * rng.choice([-1, 1], n) + rng.normal(0, 0.0005, n) for k, m in misses.items()}})


def test_the_model_is_better_only_when_the_interval_says_so(tmp_path):
    res = Results(tmp_path / "r.json")
    clear = FS.compare(res, rows({"a": 0.05, "b": 0.03, "c": 0.03, "d": 0.01}), "x", draws=300)
    assert clear["gaps"]["b"]["model_better"] and clear["gaps"]["b"]["gap"] == pytest.approx(-0.02, abs=5e-4) and clear["forecasts"]["a"]["error"] == pytest.approx(0.05, abs=5e-4)
    tie = FS.compare(Results(tmp_path / "s.json"), rows({"a": 0.05, "b": 0.03, "c": 0.03, "d": 0.03}), "x", draws=300)
    assert not tie["gaps"]["b"]["model_better"] and not tie["gaps"]["b"]["model_worse"]
    assert res.text("x.d_less_b.gap") == f"{clear['gaps']['b']['gap'] * 100:+.2f} points"


def test_a_redraw_counts_a_deal_by_its_lender_and_its_quarter():
    w = FS.two_way(np.array(["a", "a", "b"]), np.array(["1", "2", "2"]), 4000, 1)
    assert w.mean(0) == pytest.approx([1, 1, 1], abs=0.06) and ((w[:, 0] == 0) | (w[:, 0] >= 1)).all()
    assert w[:, 0].var() == pytest.approx(1.5 ** 2 - 1, abs=0.1)     # the product of two draws of two, each with variance one half
