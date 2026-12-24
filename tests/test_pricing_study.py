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
