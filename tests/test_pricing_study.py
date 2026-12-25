"""The whole pricing step, from the monthly tables to the registry and the picker, on made-up deals."""
from __future__ import annotations

import datetime as dt
import warnings

import numpy as np
import pandas as pd
import pytest

from alf import cubes, pricing, sitedata
from alf.groups import RATE_NAMES
from alf.results import Results

# Three rate bands: their place in the list, the loans' rate and the share of the balance written off each month.
BANDS = {2018: [(1, 0.05, 0.0005), (6, 0.15, 0.003), (12, 0.27, 0.008)], 2023: [(1, 0.05, 0.0005), (6, 0.15, 0.003), (12, 0.27, 0.021)]}


def rows(band: int, score: int, subsidized: int, rate: float, loses: float, months: int = 40, start: float = 5e8) -> list[dict]:
    key = dict(rate_band=band, score_band=score, used=int(score == 1), ltv_band=2, subsidized=subsidized)
    none = dict(late_balance=0.0, interest=0.0, principal=0.0, recovery=0.0, repurchase=0.0, chargeoff=0.0, adjustment=0.0, loans=0, charged_off_loans=0, promised=0.0)
    out, left = [{"month": 0, **key, **none, "balance": start, "loans": 4000, "promised": start * rate}], start
    for m in range(1, months + 1):
        paid, off, interest = left * 0.05, left * loses, left * rate / 12
        left -= paid + off
        out.append({"month": m, **key, **none, "balance": left, "interest": interest, "principal": paid, "chargeoff": off, "loans": 100})
    return out


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Four deals from each of two years by two lenders. The loans at 27% lose far more in the later year."""
    monkeypatch.setattr(cubes, "OUT", tmp_path)
    monkeypatch.setattr(pricing, "yields_at", lambda days: np.full(len(list(days)), 0.03))
    table = []
    for i, year in enumerate([2018] * 4 + [2023] * 4):
        name, lender = f"deal-{i}", "ab"[i % 2]
        cube = pd.DataFrame([r for band, rate, loses in BANDS[year] for score in (1, -1) for r in rows(band, score, 0, rate, loses)]
                            + rows(0, 4, 1, 0.01, 0.0, start=9e9))                       # a big subsidized group, which has to stay out
        for t in ("cash_rate_score", "cash_rate_ltv"):
            (tmp_path / t).mkdir(exist_ok=True)
            cube.to_parquet(tmp_path / t / f"{name}.parquet")
        table.append(dict(deal=name, lender=lender, lender_name=f"Lender {lender.upper()}", sale_year=year, first_stretch=1.0, months=40, servicing_fee=0.01, recovery_scale=1.0, bought_after_loss=0.0,
                          cutoff=dt.date(year, 1, 31), age=40, ended=False, reconciles=True))
    table.append({**table[0], "deal": "too-young", "age": 12})
    table.append({**table[0], "deal": "does-not-match", "reconciles": False})
    return pd.DataFrame(table)


def test_buybacks_are_shown_beside_the_main_result(world, tmp_path):
    """Nothing comes back in these deals, so the money has nowhere to go and the return stays where it was."""
    res = Results(tmp_path / "results.json")
    assert "buybacks" not in pricing.run(res, world, draws=20)
    world.loc[0, "bought_after_loss"] = 1e6
    out = pricing.run(res, world, draws=20)
    assert out["buybacks"]["deals"] == 1 and out["buybacks"]["more"] == 0 and list(out["buybacks"]["lenders"]) == ["Lender A"]


def buy_back_late(folder, deals, loans, months=(4, 6)):
    """Lenders pay full price for some loans at 27% that are 60 days late, in the months given."""
    for deal in deals:
        for t in ("cash_rate_score", "cash_rate_ltv"):
            cube = pd.read_parquet(folder / t / f"{deal}.parquet")
            some = cube.rate_band.eq(12) & cube.month.between(*months)
            cube["bought_late"], cube["bought_late_loans"], cube["other"] = np.where(some, cube.chargeoff * 2, 0.0), np.where(some, loans, 0), np.where(cube.month > 0, cube.balance * 0.0005, 0.0)
            cube["repurchase"] += cube.bought_late
            cube.to_parquet(folder / t / f"{deal}.parquet")


def test_loans_bought_back_late_are_counted_both_ways(world, tmp_path):
    """Lender A buys back a fifth of what its loans at 27% write off, at full price and while they are 60 days late, in months 4 to 6."""
    mine = world[:8][world[:8].lender == "a"]
    buy_back_late(tmp_path, mine.deal, 7)
    res = Results(tmp_path / "results.json")
    out = pricing.run(res, world, draws=40)
    say, value = res.text, res.value
    paid = sum(pd.read_parquet(tmp_path / "cash_rate_score" / f"{d}.parquet").query("subsidized == 0").bought_late.sum() for d in mine.deal) / 100
    assert value("pricing.late_buybacks.amount") == pytest.approx(paid) and value("pricing.late_buybacks.deals") == 4 and value("pricing.late_buybacks.loans") == 4 * 3 * 2 * 7
    assert value("pricing.late_buybacks.share") == pytest.approx(1.0) and value("pricing.late_buybacks.early") == pytest.approx(1.0) and value("pricing.late_buybacks.lenders") == 1
    top, best = (f"pricing.rate.{pricing.slug(RATE_NAMES[i])}" for i in (12, 6))
    assert value(f"{top}.late_valued") < value(f"{top}.return") and value(f"{best}.late_valued") == pytest.approx(value(f"{best}.return"), abs=1e-9)
    assert value("pricing.lender.Lender_A.late_valued") < value("pricing.lender.Lender_A.return") and value("pricing.lender.Lender_B.late_valued") == pytest.approx(value("pricing.lender.Lender_B.return"))
    assert value("pricing.year_points.late_valued.after_fee.2018.break_even") <= value("pricing.year_points.after_fee.2018.break_even") and "pricing.moved.late_valued.after_fee.break_even.answer" in res.entries
    # Late fees and the like are money the returns leave out.
    assert value("pricing.other_money.return") > value("pricing.all.return") and value("pricing.other_money.more") == pytest.approx(value("pricing.other_money.return") - value("pricing.all.return"))
    assert out["late_buybacks"]["return"][12] < out["cuts"]["rate"][-1]["return"]


def test_a_lender_that_bought_back_a_few_late_loans_has_no_row(world, tmp_path):
    """Lender B buys back four. They are in the totals, and four loans are too small a group to show."""
    deals = world[:8]
    buy_back_late(tmp_path, deals[deals.lender == "a"].deal, 7), buy_back_late(tmp_path, deals[deals.lender == "b"].deal[:1], 2, (5, 5))
    res = Results(tmp_path / "results.json")
    out = pricing.run(res, world, draws=20)
    assert res.value("pricing.late_buybacks.loans") == 4 * 3 * 2 * 7 + 4 and res.value("pricing.late_buybacks.lenders") == 2 and res.value("pricing.late_buybacks.deals") == 5
    assert "pricing.late_buybacks.Lender_A.amount" in res.entries and not [k for k in res.entries if k.startswith("pricing.late_buybacks.Lender_B")]
    assert list(out["late_buybacks"]["lenders"]) == ["Lender A"]


def test_the_tables_by_rate_hold_back_a_count_under_thirty(world, tmp_path):
    """Lender B has eight loans at 27%. The file these tables go into is public, so it leaves that count blank."""
    for deal in world[:8][world[:8].lender == "b"].deal:
        for t in ("cash_rate_score", "cash_rate_ltv"):
            cube = pd.read_parquet(tmp_path / t / f"{deal}.parquet")
            cube["loans"] = np.where(cube.rate_band.eq(12) & cube.loans.gt(0), 1, cube.loans)
            cube.to_parquet(tmp_path / t / f"{deal}.parquet")
    out = pricing.run(Results(tmp_path / "results.json"), world, draws=20)
    table = out["lender_by_rate"]
    a, b = (table["loans"][table["rows"].index(name)] for name in ("Lender A", "Lender B"))
    assert b[12] is None and a[12] > 1000 and b[6] > 1000 and sitedata.rates(out)["lender_by_rate"]["loans"] == table["loans"]


def test_bands_are_compared_inside_a_lender_and_year_too(world, tmp_path):
    """Every lender here lends at every rate, so the gaps inside one are the same as side by side in its year."""
    res = Results(tmp_path / "results.json")
    out = pricing.run(res, world, draws=40)
    key = lambda i: f"pricing.inside.{pricing.slug(RATE_NAMES[i])}"
    best = RATE_NAMES.index(out["best_band"])
    assert best == 6 and res.value(f"{key(12)}.cells") == 4 and f"{key(best)}.gap" not in res.entries
    assert res.value(f"{key(12)}.gap") == pytest.approx(0.27 - 12 * (0.008 + 0.021) / 2 - 0.114, abs=1e-3)
    assert res.value(f"{key(12)}.low") <= res.value(f"{key(12)}.gap") <= res.value(f"{key(12)}.high") and res.value(f"{key(12)}.late_gap") == pytest.approx(res.value(f"{key(12)}.gap"))
    assert res.value(f"{key(12)}.gap") < 0 < res.value(f"{key(12)}.size") == -res.value(f"{key(12)}.gap") and not res.text(f"{key(12)}.size").startswith("-")
    assert res.value("pricing.rate.14%_to_16%.by_lender_low") <= res.value("pricing.rate.14%_to_16%.return")


def test_the_whole_pricing_step(world, tmp_path):
    res = Results(tmp_path / "results.json")
    out = pricing.run(res, world, draws=50)
    assert res.value("pricing.all.deals") == 8 and res.value("pricing.all.loans") == 8 * 6 * 4000      # no young deal, no failed deal, no subsidized loan
    # Losing a share x of the balance a month takes 12x a year out of the rate.
    for year, best, worst in ((2018, RATE_NAMES[12], 0.27 - 12 * 0.008), (2023, RATE_NAMES[6], 0.27 - 12 * 0.021)):
        assert res.value(f"pricing.year_points.{year}.peak") == best
        assert res.value(f"pricing.year_points.{year}.{pricing.slug(RATE_NAMES[12])}") == pytest.approx(worst, abs=1e-3)
    assert res.text("pricing.year_points.2018.break_even") == "none" and res.text("pricing.year_points.2023.break_even") == "26%"
    assert res.text("pricing.moved.peak.answer") == "yes" and res.text("pricing.moved.peak.change") == "-12 points"
    assert res.value("pricing.used.used.loans") + res.value("pricing.used.new.loans") == 8 * 6 * 4000
    assert out["same_lenders"] == ["Lender A", "Lender B"]
    assert res.value("pricing.lender.Lender_A.share") == pytest.approx(0.5) and res.text("pricing.lender.Lender_B.share") == "50%" and "pricing.Santander.share" not in res.entries
    assert (res.text("pricing.all.best_band_floor"), res.text("pricing.all.best_band_ceiling")) == ("14%", "16%")
    assert res.value("pricing.all.cost") == pytest.approx(res.value("pricing.all.charged") - res.value("pricing.all.return"))
    assert res.text("pricing.all.cost").endswith("points")


def test_santanders_two_programs_are_added_together(world, tmp_path):
    world["lender_name"] = world.lender.map({"a": "Santander Drive", "b": "Drive"})
    res = Results(tmp_path / "results.json")
    pricing.run(res, world, draws=20)
    assert res.value("pricing.Santander.share") == pytest.approx(1.0) and res.value("pricing.lender.Drive.share") == pytest.approx(0.5)


def test_the_picker_says_what_the_study_says(world, tmp_path):
    res = Results(tmp_path / "results.json")
    pricing.run(res, world, draws=20)
    got = sitedata.picker(world)
    whole = got["all"]["cells"]["all|all"]
    assert whole["return"][-1] == pytest.approx(res.value("pricing.all.return"), abs=1e-6)
    for i in (1, 6, 12):
        assert whole["return"][i] == pytest.approx(res.value(f"pricing.rate.{pricing.slug(RATE_NAMES[i])}.return"), abs=1e-6)
    assert whole["return"][0] is None and whole["loans"][-1] == 8 * 6 * 4000
    later = got["a"]["cells"]["2023|all"]
    assert later["deals"] == 2 and later["return"][12] == pytest.approx(0.27 - 12 * 0.021, abs=1e-3)
    assert "2018|0" not in got["a"]["cells"]                                              # nobody has a score in that band


def test_what_a_better_score_was_worth_at_the_same_rate(monkeypatch):
    monkeypatch.setattr(pricing, "yields_at", lambda days: np.full(len(list(days)), 0.03))
    sample = pd.DataFrame([dict(deal=f"d{i}", first_stretch=1.0, months=40, servicing_fee=0.01, recovery_scale=1.0, cutoff=dt.date(2018, 1, 31)) for i in range(3)])
    # Band 6: scores under 620 lose 1.2 points a year more than good ones. Band 1: 0.6 points less. Band 12 has no good scores, and 620 to 659 stays out.
    groups = [(6, 1, 0.15, 0.003), (6, 3, 0.15, 0.003), (6, 6, 0.15, 0.002), (1, 2, 0.05, 0.0005), (1, 5, 0.05, 0.001), (12, 1, 0.27, 0.008), (6, 4, 0.15, 0.02), (6, -1, 0.15, 0.02)]
    cube = pd.concat([pd.DataFrame([r for band, score, rate, loses in groups for r in rows(band, score, 0, rate, loses)]).assign(at=i) for i in range(3)], ignore_index=True)
    got = pricing.same_rate(sample, cube, pricing.redraws(np.zeros(3), 20))
    assert got["bands"] == 2 and got["gap"] == pytest.approx((0.012 - 0.006) / 2, abs=2e-4) and got["low"] == pytest.approx(got["high"], abs=1e-9)
    assert got["loans"] == 3 * 5 * 4000
    # Band 6 has 12,000 good and 24,000 low scores and band 1 has 12,000 of each, so by loans the first counts for more.
    assert got["by_loans"] == pytest.approx((36 * 0.012 - 24 * 0.006) / 60, abs=2e-4)
    assert pricing.same_rate(sample, cube[cube.rate_band.eq(12)], pricing.redraws(np.zeros(3), 5)) is None


def test_the_best_rate_is_looked_for_again_without_each_lender(world, tmp_path, monkeypatch):
    """Lender B holds three quarters of the money at the highest rates, and there it loses far more than Lender A."""
    monkeypatch.setattr(pricing, "ENOUGH_DEALS", 4)
    for i, r in enumerate(world.itertuples()):
        if i < 8:
            top = rows(12, 1, 0, 0.27, 0.021 if r.lender == "b" else 0.008, start=15e8 if r.lender == "b" else 5e8)
            cube = pd.DataFrame([q for band, rate, loses in BANDS[2018][:2] for q in rows(band, 1, 0, rate, loses)] + top)
            for t in ("cash_rate_score", "cash_rate_ltv"):
                cube.to_parquet(tmp_path / t / f"{r.deal}.parquet")
    res = Results(tmp_path / "results.json")
    out = pricing.run(res, world, draws=50)
    say, worth = res.text, res.value
    # With both lenders, 14% to 16% is best. Lender B alone brings the top band down, and without it the top band is best.
    assert say("pricing.all.best_band") == RATE_NAMES[6] and worth("pricing.all.top_band_return") < worth("pricing.all.best_band_return")
    assert say("pricing.top_lender.name") == "Lender B" and worth("pricing.top_lender.share") == pytest.approx(0.75)
    assert say("pricing.top_lender.without.best_band") == RATE_NAMES[12] and worth("pricing.top_lender.without.top_band_return") == pytest.approx(0.27 - 12 * 0.008, abs=1e-3)
    assert worth("pricing.top_lender.without.top_band_return_low") <= worth("pricing.top_lender.without.top_band_return") <= worth("pricing.top_lender.without.top_band_return_high")
    assert (worth("pricing.without.count"), worth("pricing.without.same_best")) == (2, 1)
    # Inside each lender: its loans above the flat stretch against its own loans in the best band.
    assert (say("pricing.within.count"), say("pricing.within.less_names"), say("pricing.within.more_names")) == ("2", "Lender B", "Lender A")
    assert worth("pricing.within.Lender_A.gap") == pytest.approx(0.174 - 0.114, abs=1e-3) and worth("pricing.within.Lender_B.gap") == pytest.approx(0.018 - 0.114, abs=1e-3)
    assert out["flat"] == [6, 6] and out["without_top_lender"]["name"] == "Lender B" and len(out["without_top_lender"]["return"]) == len(RATE_NAMES)
    # Four deals are too few to say anything about a lender once the floor is five.
    monkeypatch.setattr(pricing, "ENOUGH_DEALS", 5)
    res = Results(tmp_path / "again.json")
    pricing.run(res, world, draws=20)
    assert res.value("pricing.within.count") == 0 and "pricing.within.Lender_A.gap" not in res.entries
    # They are named all the same, with what their loans returned and no interval.
    assert (res.value("pricing.within.few"), res.text("pricing.within.few_names")) == (2, "Lender A and Lender B")
    assert res.value("pricing.within.Lender_B.above") == pytest.approx(0.018, abs=1e-3) and res.value("pricing.within.Lender_B.best") == pytest.approx(0.114, abs=1e-3)
    assert res.value("pricing.within.Lender_B.deals") == 4 and "pricing.within.Lender_B.low" not in res.entries


def test_the_flat_stretch_is_every_band_within_a_point_of_the_best():
    flat = lambda returns: pricing.flat_stretch(np.array(returns), np.isfinite(returns))
    assert flat([0.02, 0.095, 0.10, 0.092, 0.085, 0.096]) == (1, 3)               # the last band is close too, and not next to the others
    assert flat([np.nan, 0.05, 0.10, np.nan, 0.10]) == (2, 2)


def test_every_cell_of_the_heat_map_has_its_own_yardstick(world, tmp_path, monkeypatch):
    monkeypatch.setattr(pricing, "yields_at", lambda days: np.array([0.01 if d.year == 2018 else 0.05 for d in days]))
    out = pricing.run(Results(tmp_path / "results.json"), world, draws=5)
    grid = out["score_by_rate"]
    i, j = next((i, j) for i, row in enumerate(grid["return"]) for j, v in enumerate(row) if v is not None)
    assert grid["treasury"][i][j] == pytest.approx(0.03, abs=1e-6) and grid["treasury"][0][0] is None     # half the money from each year
    assert sitedata.rates(out)["score_by_rate"]["treasury"][i][j] == pytest.approx(0.03, abs=1e-5)


def test_names_in_a_sentence():
    assert [pricing.listed(x) for x in ([], ["a"], ["a", "b"], ["a", "b", "c"])] == ["none", "a", "a and b", "a, b and c"]


def test_a_better_score_is_also_judged_inside_each_lender(world, tmp_path, monkeypatch):
    """Good scores lose less at Lender A and more at Lender B, at the same rate."""
    monkeypatch.setattr(pricing, "ENOUGH_DEALS", 4)
    for i, r in enumerate(world.itertuples()):
        if i < 8:
            good = 0.001 if r.lender == "a" else 0.004
            cube = pd.DataFrame(rows(6, 1, 0, 0.15, 0.003) + rows(6, 6, 0, 0.15, good) + rows(1, 1, 0, 0.05, 0.0005))
            for t in ("cash_rate_score", "cash_rate_ltv"):
                cube.to_parquet(tmp_path / t / f"{r.deal}.parquet")
    res = Results(tmp_path / "results.json")
    pricing.run(res, world, draws=30)
    lenders = "pricing.same_rate.lenders."
    assert (res.value(lenders + "count"), res.text(lenders + "more_names"), res.text(lenders + "less_names"), res.value(lenders + "unclear")) == (2, "Lender A", "Lender B", 0)
    assert res.value(lenders + "Lender_A.gap") == pytest.approx(0.024, abs=1e-3) and res.value(lenders + "Lender_B.gap") == pytest.approx(-0.012, abs=1e-3)


def test_the_interval_of_a_group_no_draw_has_loans_for_is_blank_without_a_warning():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        low, high = pricing.interval(np.array([[1.0, np.nan], [2.0, np.nan], [3.0, np.nan]]))
    assert low[0] == pytest.approx(1.05) and high[0] == pytest.approx(2.95) and np.isnan([low[1], high[1]]).all()
