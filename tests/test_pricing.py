"""The return after losses, on made-up deals whose answer is known in advance."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from alf import pricing


@pytest.fixture(autouse=True)
def flat_yield(monkeypatch):
    monkeypatch.setattr(pricing, "yields_at", lambda days: np.full(len(list(days)), 0.03))


def pool(rate: float, months: int, stretch: float = 1.0, pays: float = 0.03, loses: float = 0.0, back: float = 0.0, start: float = 1_000_000.0,
         at: int = 0, band: int = 0, late_share: float = 0.0) -> list[dict]:
    """A pool that pays interest at `rate`, returns a share `pays` of its balance each month and writes off a
    share `loses`, of which a share `back` is recovered at once."""
    rows = [dict(at=at, month=0, rate_band=band, balance=start, late_balance=0.0, interest=0.0, principal=0.0, recovery=0.0, repurchase=0.0, chargeoff=0.0, loans=5000, charged_off_loans=0, promised=start * rate)]
    left = start
    for m in range(1, months + 1):
        length = stretch if m == 1 else 1.0
        interest, off = left * ((1 + rate / 12) ** length - 1), left * loses
        paid = left * pays
        left -= paid + off
        rows.append(dict(at=at, month=m, rate_band=band, balance=left, late_balance=left * late_share, interest=interest, principal=paid, recovery=off * back, repurchase=0.0,
                         chargeoff=off, loans=0, charged_off_loans=0, promised=0.0))
    return rows


def deals(*rows: dict) -> pd.DataFrame:
    base = dict(first_stretch=1.0, months=48, servicing_fee=0.01, recovery_scale=1.0, bought_after_loss=0.0, cutoff=dt.date(2020, 1, 31), age=48, ended=True, reconciles=True)
    return pd.DataFrame([{**base, "deal": f"d{i}", **r} for i, r in enumerate(rows)])


def followed(table: pd.DataFrame, *pools: list[dict], groups: int = 1) -> pricing.Cash:
    cube = pd.DataFrame([r for p in pools for r in p])
    return pricing.follow(table, cube, cube.rate_band.to_numpy(), list(range(groups)))


@pytest.mark.parametrize("stretch", [1.0, 2.0, 0.92, 1.4])
def test_a_pool_that_pays_as_agreed_earns_its_rate(stretch):
    """Whatever the length of the first period, and with a third of the pool still open at the end."""
    cash = followed(deals(dict(first_stretch=stretch)), pool(0.18, 48, stretch))
    assert pricing.after_losses(cash)[0] == pytest.approx(0.18, abs=2e-4)
    assert pricing.after_losses(cash, fee=True)[0] == pytest.approx(0.17, abs=6e-4)
    assert pricing.treasury(cash)[0] == pytest.approx(0.03)


def test_losses_and_recoveries_move_the_return_by_the_right_amount():
    """Losing 1% of the balance a month and getting 40% of it back costs 0.6% a month, or 7.2 points a year."""
    cash = followed(deals({}), pool(0.18, 48, loses=0.01, back=0.4))
    assert pricing.after_losses(cash)[0] == pytest.approx(0.18 - 0.072, abs=1e-4)
    half = followed(deals(dict(recovery_scale=0.5)), pool(0.18, 48, loses=0.01, back=0.4))
    assert pricing.after_losses(half)[0] == pytest.approx(0.18 - 0.096, abs=1e-4)          # half the recoveries after costs
    assert pricing.after_losses(half, scaled=False)[0] == pytest.approx(0.18 - 0.072, abs=1e-4)


def test_money_for_loans_bought_back_after_their_loss_counts_as_recovered():
    pools = pool(0.15, 48, loses=0.01, back=0.4), pool(0.15, 48, loses=0.01, back=0.4, at=1)
    off = sum(r["chargeoff"] for r in pools[0])
    table = deals({"bought_after_loss": off * 0.2}, {"bought_after_loss": 0.0, "recovery_scale": 0.9})
    counted = pricing.with_buybacks(table, pd.DataFrame(pools[0] + pools[1]))
    assert counted.recovery_scale.tolist() == pytest.approx([1.5, 0.9])           # 40% came back, and 20% more was paid
    assert followed(counted, *pools).came_back[0, 0] == pytest.approx(off * 0.6)
    assert table.recovery_scale.tolist() == [1.0, 0.9]


def test_loans_bought_back_late_can_be_valued_as_late_loans():
    """The lender pays full price for a tenth of what is charged off elsewhere. The main return counts the money, because the deal got it.
    The other one values those loans like a late loan that is still open: at what comes back on a loan written off."""
    rows = pool(0.18, 48, loses=0.01, back=0.4)
    for r in rows[1:]:
        r["bought_late"], r["bought_late_loans"] = 0.25 * r["principal"], 3
        r["repurchase"], r["principal"] = 0.25 * r["principal"], 0.75 * r["principal"]
    cash = followed(deals({}), rows)
    main, late = pricing.after_losses(cash)[0], pricing.after_losses(cash, late_buybacks=True)[0]
    assert main == pytest.approx(0.18 - 0.072, abs=1e-4)
    assert late == pytest.approx(0.18 - 0.072 - 12 * 0.25 * 0.03 * (1 - 0.4), abs=1e-4)      # 0.75% of the balance a month, and 40 cents on the dollar comes back
    assert cash.bought_late.sum() == pytest.approx(sum(r["repurchase"] for r in rows))


def test_other_money_adds_to_the_return_where_it_is_money():
    """BMW's column shows the same few hundred dollars every month on loans that pay nothing."""
    rows = [{**r, "other": 0.001 * r["balance"] if r["month"] else 0.0} for r in pool(0.18, 48)]
    for lender, more in (("drive", 0.012 * 0.97), ("bmw", 0.0)):
        cash = followed(deals(dict(lender=lender)), rows)
        assert pricing.after_losses(cash, others=True)[0] - pricing.after_losses(cash)[0] == pytest.approx(more, abs=2e-4)
        assert (cash.other.sum() > 0) == (lender == "drive")


def test_an_interval_can_redraw_lenders_and_not_deals():
    """Three deals of one lender move together. The draws give all of them the same weight."""
    names = np.array(["a", "a", "a", "b", "c"])
    w = pricing.redraw_lenders(names, 4000)
    assert (w[:, 0] == w[:, 1]).all() and (w[:, 1] == w[:, 2]).all()
    assert (w[:, 0] + w[:, 3] + w[:, 4] == 3).all() and w[:, 0].std() > 0.5
    pools = [pool(0.10 if i < 3 else 0.20, 48, at=i) for i in range(5)]
    t = pricing.table(followed(deals(*[{}] * 5), *pools), ["all"], pricing.redraws(np.zeros(5), 400), w).iloc[0]
    assert t.by_lender_low == pytest.approx(0.10, abs=1e-3) and t.by_lender_high == pytest.approx(0.20, abs=1e-3)
    assert t.return_low < t["return"] < t.return_high < t.by_lender_high - 0.01


def test_a_band_is_compared_with_the_best_one_inside_a_lender_and_year():
    """Lender B lends at the highest rates and does badly everywhere. Side by side the top band looks 6 points worse. Inside a lender it is 1.2."""
    made, table = [], []
    for i, (lender, extra) in enumerate([("a", 0.0), ("b", 0.01)] * 2):
        for band, rate, loses, start in ((0, 0.10, 0.001, 9e6 if lender == "a" else 1e6), (1, 0.17, 0.001, 5e6), (2, 0.28, 0.0108, 1e6 if lender == "a" else 9e6)):
            made.append(pool(rate, 48, loses=loses + extra, at=i, band=band, start=start))
        table.append(dict(lender=lender, lender_name=lender.upper(), sale_year=2020 + i // 2))
    t, cube = deals(*table), pd.DataFrame([r for p in made for r in p])
    whole = pricing.after_losses(pricing.follow(t, cube, cube.rate_band.to_numpy(), [0, 1, 2]))
    got = pricing.inside_lender_and_year(t, cube, cube.rate_band.to_numpy(), 3, best=1, draws=200)
    assert whole[2] - whole[1] < -0.04
    assert got["cells"].tolist() == [4, 4, 4] and got["gap"][1] == 0 and got["gap"][2] == pytest.approx(0.28 - 0.17 - 12 * 0.0098, abs=3e-4) and got["gap"][0] == pytest.approx(-0.07, abs=3e-4)
    assert got["low"][2] <= got["gap"][2] <= got["high"][2]
    small = cube.assign(loans=np.where((cube["at"] == 0) & (cube.rate_band == 2), 10, cube.loans))
    assert pricing.inside_lender_and_year(t, small, small.rate_band.to_numpy(), 3, best=1, draws=20)["cells"].tolist() == [4, 4, 3]


def test_the_three_ways_to_value_what_is_still_open():
    cash = followed(deals(dict(months=24)), pool(0.18, 24, loses=0.01, back=0.4, late_share=0.1))
    main, high, low = (pricing.after_losses(cash, how=h)[0] for h in ("main", "high", "low"))
    assert high == pytest.approx(0.18 - 0.072, abs=1e-4)
    assert low < main < high


def test_deals_on_different_calendars_are_pooled_by_balance():
    """Two deals with the same rate and different first periods, one twice the size, earn that rate together."""
    cash = followed(deals(dict(first_stretch=2.0), dict(first_stretch=0.92, months=40)), pool(0.12, 48, 2.0), pool(0.12, 40, 0.92, start=2e6, at=1))
    assert pricing.after_losses(cash)[0] == pytest.approx(0.12, abs=2e-4)
    assert cash.out.sum() == 3e6 and cash.fee.sum() > 0
    # Counting a deal twice is the same as having two of it.
    twice = pricing.after_losses(cash, np.array([[2, 1], [1, 1]]))
    assert twice.shape == (2, 1) and twice[0, 0] == pytest.approx(0.12, abs=2e-4)


def test_no_cash_is_lost_on_the_way():
    rows = pool(0.21, 48, 1.37, loses=0.008, back=0.45)
    cash = followed(deals(dict(first_stretch=1.37)), rows)
    sums = {k: sum(r[k] for r in rows) for k in ("interest", "principal", "recovery", "chargeoff")}
    assert cash.paid.sum() == pytest.approx(sums["interest"] + sums["principal"]) and cash.recovered.sum() == pytest.approx(sums["recovery"])
    assert cash.open_good.sum() + cash.open_late.sum() == pytest.approx(rows[-1]["balance"])
    assert cash.lost.sum() == pytest.approx(sums["chargeoff"])


def test_where_higher_rates_stop_paying():
    """Bands at 10%, 14%, 18% and 22%, where losses climb faster than the rate from the third on."""
    pools = [pool(r, 48, loses=l, band=b) for b, (r, l) in enumerate([(0.10, 0.001), (0.14, 0.002), (0.18, 0.0100), (0.22, 0.0170)])]
    cash = followed(deals({}), *pools, groups=4)
    got = pricing.after_losses(cash)
    assert np.allclose(got, [0.088, 0.116, 0.060, 0.016], atol=2e-4)
    peak, level = pricing.turning_points(cash)
    assert (int(peak), int(level)) == (1, 3)                                             # best at 14%, below the 3% yield from 22% up


def test_redraws_keep_the_number_of_deals_in_each_stratum():
    strata = np.array([2018] * 5 + [2023] * 3)
    w = pricing.redraws(strata, 200)
    assert (w[:, :5].sum(1) == 5).all() and (w[:, 5:].sum(1) == 3).all() and w.std() > 0


def test_small_groups_are_not_shown():
    small = pool(0.18, 48)
    small[0]["loans"] = 29
    assert np.isnan(pricing.table(followed(deals({}), small), ["x"])["return"][0])


def test_the_rate_charged_is_weighted_by_balance():
    cash = followed(deals({}, {}), pool(0.10, 48, start=3e6), pool(0.20, 48, start=1e6, at=1))
    got = pricing.table(cash, ["all"]).iloc[0]
    assert got.charged == pytest.approx(0.125) and got["return"] == pytest.approx(0.125, abs=4e-3)


def test_adding_groups_up_gives_the_same_return_as_following_them_together():
    """The picker adds up small groups. It has to agree with the study, which follows each group from the start."""
    parts = [pool(0.18, 40, loses=0.01, back=0.4, band=0), pool(0.24, 48, 1.4, loses=0.02, back=0.3, at=1, band=1, late_share=0.1)]
    table = deals(dict(months=40), dict(first_stretch=1.4, recovery_scale=0.8, servicing_fee=0.03))
    fine = followed(table, *parts, groups=2)
    together = [dict(r, rate_band=0) for p in parts for r in p]
    whole = followed(table, together)
    small = pricing.collapse(fine, np.ones(2, bool), np.array([0, 0]), 1)
    for how in ({}, {"fee": True}, {"how": "low"}):
        assert pricing.after_losses(small, **how)[0] == pytest.approx(pricing.after_losses(whole, **how)[0], abs=1e-9)
    assert pricing.treasury(small)[0] == pytest.approx(pricing.treasury(whole)[0]) and small.loans[0, 0] == whole.loans.sum()
