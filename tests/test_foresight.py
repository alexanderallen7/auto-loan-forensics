"""The four loss forecasts, on made-up deals: what each may use, and how the comparison adds up."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from alf import config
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


def test_the_recovery_rate_is_read_only_from_reports_filed_before_the_day():
    """And every deal it picks is one it can read: a report filed on the day itself counts for neither."""
    day = dt.date(2020, 1, 1)
    old = [deal(f"a{i}", dt.date(2017, 1 + i, 1), 60) for i in range(3)]
    for d in old:
        d.back = np.where(d.filed < np.datetime64(day), d.gross * 0.4, d.gross * 0.9)                   # later reports say something else
    just = deal("just", dt.date(2018, 6, 1), 60)
    just.filed, just.back = just.filed + (np.datetime64(day) - just.filed[config.MIN_RATIO_MONTHS - 1]), just.gross * 0.9      # its year of results comes out on the day
    test = deal("test", dt.date(2020, 1, 15), 40)
    assert FS.recovery_rate(book(*old, test), test, day) == pytest.approx(0.4)
    fourth = deal("fourth", dt.date(2016, 1, 1), 60)
    fourth.back = fourth.gross * 0.8
    assert FS.recovery_rate(book(*old, just, fourth, test), test, day) == pytest.approx((0.4 * (35 + 34 + 33) + 0.8 * 47) / (35 + 34 + 33 + 47))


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


def test_every_deal_is_set_against_its_number_at_its_latest_report_by_year_of_sale(tmp_path):
    """Finished or still running. A deal under a year old is left out, and so is one without a number."""
    old = [deal(f"o{i}", dt.date(2018, 1 + i, 1), 48, per_month=0.002, ended=True) for i in range(3)]
    new = [deal("n0", dt.date(2025, 1, 1), 20, per_month=0.006), deal("n1", dt.date(2025, 2, 1), 19, per_month=0.003), deal("n2", dt.date(2025, 3, 1), 18, per_month=0.005),
           deal("young", dt.date(2025, 12, 1), 11, per_month=0.05), deal("silent", dt.date(2025, 1, 1), 20, per_month=0.05, curve=None)]
    res = Results(tmp_path / "r.json")
    out = FS.at_the_latest_report(res, book(*old, *new))
    assert out["years"]["2018"] == {"deals": 3, "above": 0, "median": pytest.approx(0.5)}
    assert out["years"]["2025"] == {"deals": 3, "above": 2, "median": pytest.approx(1.25)}
    assert (out["deals"], out["above"]) == (6, 2)
    assert res.text("foresight.now.years.2025.above") == "2" and res.text("foresight.now.years.2025.median_words") == "125%" and res.value("foresight.now.least_months") == 12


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


def test_deals_without_a_published_number_count_too_when_the_model_meets_the_lenders_record(tmp_path):
    """The main test needs a published number. Lender l4 publishes none, and the model missed it by most."""
    t = rows({"a": 0.05, "b": 0.03, "c": 0.02, "d": 0.01}).assign(target="36", lender_name=lambda x: x.lender.str.upper())
    theirs = t.lender == "l4"
    t["d"] = t.d.where(~theirs, t.actual - 0.08)
    t["a"] = t.a.where(~theirs, np.nan).astype(object).where(lambda x: x.notna(), None)
    t.loc[0, "c"] = np.nan                                                    # no earlier deals of the lender, so nothing to compare
    res = Results(tmp_path / "r.json")
    got = FS.every_deal(res, t.astype({"c": object}).where(lambda x: x.notna(), None), "36", draws=100)
    assert got["deals"] == 39 and res.value("foresight.everyone.36.deals") == 39 and "a" not in got["forecasts"]
    assert got["forecasts"]["d"]["error"] == pytest.approx((31 * 0.01 + 8 * 0.08) / 39, abs=5e-4) and got["forecasts"]["c"]["error"] == pytest.approx(0.02, abs=5e-4)
    assert got["worst"] == "L4" and res.text("foresight.everyone.36.worst.name") == "L4" and res.value("foresight.everyone.36.worst.deals") == 8
    assert res.value("foresight.everyone.36.worst.d.error") == pytest.approx(0.08) and res.value("foresight.everyone.36.worst.d.bias") == pytest.approx(-0.08) and res.value("foresight.everyone.36.worst.above") == 8


def test_a_redraw_counts_a_deal_by_its_lender_and_its_quarter():
    w = FS.two_way(np.array(["a", "a", "b"]), np.array(["1", "2", "2"]), 4000, 1)
    assert w.mean(0) == pytest.approx([1, 1, 1], abs=0.06) and ((w[:, 0] == 0) | (w[:, 0] >= 1)).all()
    assert w[:, 0].var() == pytest.approx(1.5 ** 2 - 1, abs=0.1)     # the product of two draws of two, each with variance one half
