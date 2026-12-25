"""The whole pricing step, from the monthly tables to the registry and the picker, on made-up deals."""
from __future__ import annotations

import datetime as dt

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
    assert res.value("pricing.all.cost") == pytest.approx(res.value("pricing.all.charged") - res.value("pricing.all.return"))
    assert res.text("pricing.all.cost").endswith("points")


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
