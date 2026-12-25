"""Question 1: did the interest rate cover the losses? (docs/plan.md, section 7)

Follow the cash. For each group of loans, the balance at cutoff is money out, and interest, principal and
recoveries are money back. The yearly return after losses is the rate that makes the two worth the same.
Deals start on different days, so each month's cash is put at its true age: a payment 1.4 months after the
cutoff is split between months 1 and 2, which moves no money and keeps its average date.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes, returns
from .groups import LTV_NAMES, RATE_NAMES, SCORE_NAMES
from .ingest import outside
from .results import Results, fmt_big, fmt_int, fmt_pct, fmt_points, slug

AGES = 110                                       # months, 0 to 109. The longest deal so far runs under 90
TAIL = 6                                         # months of losses behind the low valuation of what is still open
SANTANDER = ("Santander Drive", "Drive")          # two programs of one lender
OTHER_STANDS = ("bmw",)                          # shows the same few hundred dollars every month on loans that pay nothing, so it isn't money received


@dataclass
class Cash:
    """Money by deal, group and age. `out` is the balance at cutoff. The rest are dollars at each age."""
    deals: list[str]
    groups: list
    loans: np.ndarray                            # deal, group
    out: np.ndarray                              # deal, group
    paid: np.ndarray                             # deal, group, age: interest, principal and buybacks
    recovered: np.ndarray                        # deal, group, age: scaled to the lender's own after-cost total
    fee: np.ndarray                              # deal, group, age: the servicing fee
    open_good: np.ndarray                        # deal, group, age: left at the last report, under 60 days late
    open_late: np.ndarray                        # deal, group, age: left at the last report, 60 days late or more
    interest: np.ndarray                         # deal, group
    lost: np.ndarray                             # deal, group: charged off
    came_back: np.ndarray                        # deal, group: recovered, scaled
    raw_scale: np.ndarray                        # deal: the scale that was applied to recoveries
    tail_loss: np.ndarray                        # deal, group: net loss over the last six months
    tail_left: np.ndarray                        # deal, group: balance that left the pool over the last six months
    yardstick: np.ndarray                        # deal: 2-year Treasury yield on the cutoff date, on the monthly basis
    charged_off: np.ndarray = field(default_factory=lambda: np.zeros(0))
    promised: np.ndarray = field(default_factory=lambda: np.zeros(0))       # deal, group: a year's interest at the loans' own rates
    bought_late: np.ndarray | None = None        # deal, group, age: the part of `paid` that bought back loans 60 days late or more
    other: np.ndarray | None = None              # deal, group, age: late fees and the like, which the returns leave out


def eligible(deals: pd.DataFrame) -> pd.DataFrame:
    """Deals that reconcile and are old enough to judge: 36 months of reports, or ended."""
    return deals[deals.reconciles & ((deals.age >= config.JUDGE_MONTHS) | deals.ended)].reset_index(drop=True)


def load_cube(table: str, names: list[str]) -> pd.DataFrame:
    """One cube for some deals, in dollars, with the deal's position in `names`."""
    parts = []
    for i, name in enumerate(names):
        part = pq.read_table(cubes.OUT / table / f"{name}.parquet").to_pandas()
        part.insert(0, "at", i)
        parts.append(part)
    cube = pd.concat(parts, ignore_index=True)
    money = [c for c in ("balance", "late_balance", "interest", "principal", "recovery", "repurchase", "chargeoff", "adjustment", "bought_late", "other", "promised") if c in cube]
    cube[money] = cube[money] / 100
    return cube


def yields_at(days) -> np.ndarray:
    t = pq.read_table(outside.YIELDS)
    known, rates = t["day"].to_pylist(), t["yield_2y"].to_pylist()
    return returns.same_basis(np.array([outside.yield_on(known, rates, d) for d in days]))


def follow(deals: pd.DataFrame, cube: pd.DataFrame, group: np.ndarray, groups: list) -> Cash:
    """Line the cash up by deal, group and age. `group` holds each cube row's position in `groups`, or -1."""
    D, G = len(deals), len(groups)
    keep = group >= 0
    c, g = cube[keep], group[keep]
    d, m = c["at"].to_numpy(), c["month"].to_numpy()
    zero = m == 0
    at_cutoff = lambda x: np.bincount(d[zero] * G + g[zero], x[zero], D * G).reshape(D, G)
    whole = lambda x: np.bincount(d * G + g, x, D * G).reshape(D, G)
    stretch, months = deals.first_stretch.to_numpy(float), deals.months.to_numpy(int)
    fee_rate = deals.servicing_fee.fillna(0).to_numpy(float)
    age = np.where(zero, 0.0, stretch[d] + m - 1)
    low = np.floor(age).astype(int)
    part = age - low

    def spread(x: np.ndarray) -> np.ndarray:
        cell = (d * G + g) * AGES
        return (np.bincount(cell + low, x * (1 - part), D * G * AGES) + np.bincount(cell + np.minimum(low + 1, AGES - 1), x * part, D * G * AGES)).reshape(D, G, AGES)

    col = lambda name: c[name].fillna(0).to_numpy(float) if name in c else np.zeros(len(c))
    stands = np.array([x in OTHER_STANDS for x in deals.lender]) if "lender" in deals else np.zeros(D, bool)
    scale = deals.recovery_scale.fillna(1.0).to_numpy(float)
    recovered = col("recovery") * scale[d]
    flows = ~zero
    # The fee is charged on the balance each month opens with.
    monthly = np.zeros((D, G, int(months.max()) + 2))
    np.add.at(monthly, (d, g, m), col("balance"))
    late = np.zeros_like(monthly)
    np.add.at(late, (d, g, m), col("late_balance"))
    fee = np.zeros((D, G, AGES))
    good_end, late_end = np.zeros((D, G, AGES)), np.zeros((D, G, AGES))
    tail_left = np.zeros((D, G))
    for i in range(D):
        lo = np.floor(stretch[i] + np.arange(months[i])).astype(int)
        fr = stretch[i] + np.arange(months[i]) - lo
        length = np.where(np.arange(months[i]) == 0, max(stretch[i], 0.0), 1.0)
        opens = monthly[i, :, :months[i]] * fee_rate[i] / 12 * length
        np.add.at(fee[i].T, lo, (opens * (1 - fr)).T)
        np.add.at(fee[i].T, np.minimum(lo + 1, AGES - 1), (opens * fr).T)
        end, a = months[i], stretch[i] + months[i] - 1
        k, f = int(np.floor(a)), a - np.floor(a)
        for array, left in ((good_end, monthly[i, :, end] - late[i, :, end]), (late_end, late[i, :, end])):
            array[i, :, k] += left * (1 - f)
            array[i, :, min(k + 1, AGES - 1)] += left * f
        tail_left[i] = monthly[i, :, max(end - TAIL, 0)] - monthly[i, :, end]
    recent = flows & (m > months[d] - TAIL)
    tail_loss = np.bincount(d[recent] * G + g[recent], (col("chargeoff") - recovered)[recent], D * G).reshape(D, G)
    return Cash(deals=list(deals.deal), groups=list(groups), loans=at_cutoff(col("loans")), out=at_cutoff(col("balance")),
                paid=spread(np.where(flows, col("interest") + col("principal") + col("repurchase"), 0)), recovered=spread(np.where(flows, recovered, 0)),
                fee=fee, open_good=good_end, open_late=late_end, interest=whole(col("interest")), lost=whole(col("chargeoff")), came_back=whole(recovered),
                raw_scale=scale, tail_loss=tail_loss, tail_left=tail_left, yardstick=yields_at(deals.cutoff),
                charged_off=whole(col("charged_off_loans")), promised=at_cutoff(col("promised")),
                bought_late=spread(np.where(flows, col("bought_late"), 0)), other=spread(np.where(flows & ~stands[d], col("other"), 0)))


def collapse(cash: Cash, deals: np.ndarray, into: np.ndarray, groups: int) -> Cash:
    """Some deals added up into one, with the old groups put into new ones. `into` holds each old group's new
    position, or -1. The result gives the same return as following the new groups from the start."""
    put = np.zeros((cash.out.shape[1], groups))
    put[np.flatnonzero(into >= 0), into[into >= 0]] = 1
    add = lambda x: np.tensordot(x[deals].sum(0), put, (0, 0))
    flat = lambda x: add(x)[None]
    by_age = lambda x: np.moveaxis(add(x), -1, 0)[None]
    out = flat(cash.out)
    with np.errstate(divide="ignore", invalid="ignore"):
        yardstick = np.nan_to_num((flat(cash.out * cash.yardstick[:, None]) / out)[0])
    # One Treasury yield per group does not fit one per deal, so each group carries its own in `yardstick`.
    return Cash(["all"], list(range(groups)), flat(cash.loans), out, by_age(cash.paid), by_age(cash.recovered), by_age(cash.fee), by_age(cash.open_good), by_age(cash.open_late),
                flat(cash.interest), flat(cash.lost), flat(cash.came_back), np.ones(1), flat(cash.tail_loss), flat(cash.tail_left), yardstick, flat(cash.charged_off), flat(cash.promised), by_age(cash.bought_late), by_age(cash.other))


def worth(cash: Cash, weights: np.ndarray, how: str = "main", fee: bool = False, scaled: bool = True, late_buybacks: bool = False, others: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Money out and money back for each draw and group. `weights` is shaped (draws, deals).

    With `late_buybacks`, a loan the lender bought back while it was 60 or more days late counts for what such a loan is
    worth while it is open, at the group's own recovery rate, and not for the full price. `others` adds late fees and the like."""
    w = np.atleast_2d(weights).astype(float)
    G, D = cash.out.shape[1], cash.out.shape[0]
    total = lambda x: w @ x
    cube = lambda x: (w @ x.reshape(D, -1)).reshape(len(w), G, AGES)
    rec = cash.recovered if scaled else cash.recovered / cash.raw_scale[:, None, None]
    back_total = cash.came_back if scaled else cash.came_back / cash.raw_scale[:, None]
    back = cube(cash.paid) + cube(rec)
    if fee:
        back -= cube(cash.fee)
    if others:
        back += cube(cash.other)
    with np.errstate(divide="ignore", invalid="ignore"):
        recovery_rate = np.nan_to_num(total(back_total) / total(cash.lost), nan=0.0, posinf=0.0)
        loss_per_dollar = np.nan_to_num(total(cash.tail_loss) / total(cash.tail_left), nan=0.0, posinf=0.0)
    if late_buybacks:
        back -= cube(cash.bought_late) * (1 - np.clip(recovery_rate, 0, 1))[..., None]
    good, late = cube(cash.open_good), cube(cash.open_late)
    back += returns.closing_value(good + late, late, recovery_rate[..., None], how, loss_per_dollar[..., None])
    return total(cash.out), back


def after_losses(cash: Cash, weights: np.ndarray | None = None, **how) -> np.ndarray:
    """The yearly return after losses for each draw (or once, for the deals as they are) and group."""
    once = weights is None
    out, back = worth(cash, np.ones((1, len(cash.deals))) if once else weights, **how)
    rate = returns.yearly_return(out, back, first_age=0)
    return rate[0] if once else rate


def treasury(cash: Cash, weights: np.ndarray | None = None) -> np.ndarray:
    """The Treasury yield next to each group, weighted by balance."""
    if cash.deals == ["all"]:                                   # already added up
        return np.where(cash.out[0] > 0, cash.yardstick, np.nan)
    w = np.ones((1, len(cash.deals))) if weights is None else np.atleast_2d(weights)
    with np.errstate(divide="ignore", invalid="ignore"):
        got = (w @ (cash.out * cash.yardstick[:, None])) / (w @ cash.out)
    return got[0] if weights is None else got


def redraws(strata: np.ndarray, draws: int = config.RETURN_DRAWS, seed: int = config.SEED) -> np.ndarray:
    """How many times each deal is picked when whole deals are redrawn, within each stratum."""
    rng = np.random.default_rng(seed)
    out = np.zeros((draws, len(strata)), np.int16)
    for s in pd.unique(pd.Series(strata)):
        at = np.flatnonzero(strata == s)
        picks = rng.integers(0, len(at), (draws, len(at)))
        for j in range(len(at)):
            out[:, at[j]] = (picks == j).sum(axis=1)
    return out


def redraw_lenders(lenders: np.ndarray, draws: int = config.RETURN_DRAWS, seed: int = config.SEED + 17) -> np.ndarray:
    """How many times each deal is picked when whole lenders are redrawn. All of a lender's deals go in or out together."""
    names, at = np.unique(np.asarray(lenders, str), return_inverse=True)
    return np.random.default_rng(seed).multinomial(len(names), np.full(len(names), 1 / len(names)), draws)[:, at].astype(np.int16)


def interval(values: np.ndarray, level: float = 0.95) -> tuple[np.ndarray, np.ndarray]:
    edge = (1 - level) / 2 * 100
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.filterwarnings("ignore", "All-NaN slice encountered")          # no draw has loans in that group, and its interval stays blank
        return np.nanpercentile(values, edge, axis=0), np.nanpercentile(values, 100 - edge, axis=0)


def table(cash: Cash, names: list[str], weights: np.ndarray | None = None, by_lender: np.ndarray | None = None) -> pd.DataFrame:
    """Everything reported for a cut: the return before and after the fee with its interval, the
    yardstick, the brackets, and the plain totals beside it. `by_lender` holds draws of whole lenders, for a second interval."""
    share = lambda x: x / np.where(cash.out.sum(0) > 0, cash.out.sum(0), np.nan)
    rows = pd.DataFrame({"group": names, "deals": (cash.out > 0).sum(0), "loans": cash.loans.sum(0).astype(int), "balance": cash.out.sum(0),
                         "charged": share(cash.promised.sum(0)), "return": after_losses(cash), "cost": np.nan, "after_fee": after_losses(cash, fee=True), "treasury": treasury(cash),
                         "all_open_paid": after_losses(cash, how="high"), "open_marked_down": after_losses(cash, how="low"),
                         "recoveries_unscaled": after_losses(cash, scaled=False), "late_valued": after_losses(cash, late_buybacks=True), "interest_share": share(cash.interest.sum(0)),
                         "loss_share": share((cash.lost - cash.came_back).sum(0)), "charged_off_share": cash.charged_off.sum(0) / np.maximum(cash.loans.sum(0), 1),
                         "recovery_rate": cash.came_back.sum(0) / np.where(cash.lost.sum(0) > 0, cash.lost.sum(0), np.nan)})
    rows["cost"] = rows["charged"] - rows["return"]
    if weights is not None:
        rows["return_low"], rows["return_high"] = interval(after_losses(cash, weights))
        rows["after_fee_low"], rows["after_fee_high"] = interval(after_losses(cash, weights, fee=True))
    if by_lender is not None:
        rows["by_lender_low"], rows["by_lender_high"] = interval(after_losses(cash, by_lender))
    rows.loc[rows.loans < config.MIN_GROUP, [c for c in rows if c not in ("group", "deals", "loans")]] = np.nan
    return rows


def turning_points(cash: Cash, weights: np.ndarray | None = None, **how) -> tuple[np.ndarray, np.ndarray]:
    """For each draw: the rate band with the highest return, and the lowest band from which that band and
    every higher one returned less than the Treasury yield (-1 when there is none). Only bands with at
    least 1,000 loans in the deals as they are count."""
    usable = cash.loans.sum(0) >= config.MIN_BAND_LOANS
    rate = after_losses(cash, weights, **how)
    overall = np.ones((1, len(cash.deals))) if weights is None else np.atleast_2d(weights)
    pool = (overall @ (cash.out.sum(1) * cash.yardstick)) / (overall @ cash.out.sum(1))
    peak = returns.peak_band(np.nan_to_num(rate, nan=-np.inf), usable)
    level = returns.break_even_band(rate, pool if weights is not None else pool[0], usable)
    return peak, level


# ------------------------------------------------------------------------------------------- the study
ABOVE_ALL = 0.30                                 # where a break-even is put when even the top band clears the yield
CUTS = {"rate": ("cash_rate_score", "rate_band", RATE_NAMES), "score": ("cash_rate_score", "score_band", [*SCORE_NAMES, "no score"]),
        "used": ("cash_rate_ltv", "used", ["new", "used"]), "ltv": ("cash_rate_ltv", "ltv_band", [*LTV_NAMES, "no vehicle value"])}
SHOWN = {"charged": "average interest rate on the loans", "return": "yearly return after losses", "cost": "average rate less the return after losses, points a year", "after_fee": "the same after the servicing fee", "treasury": "2-year Treasury yield",
         "interest_share": "interest collected, share of balance at cutoff", "loss_share": "net loss, share of balance at cutoff",
         "charged_off_share": "share of loans charged off", "recovery_rate": "recovered per dollar charged off",
         "all_open_paid": "return if every open loan pays in full", "open_marked_down": "return with open loans marked down",
         "recoveries_unscaled": "return with recoveries as filed", "late_valued": "return with loans bought back while 60 or more days late valued as late loans",
         "return_low": "lower end of the 95% interval", "return_high": "upper end of the 95% interval",
         "after_fee_low": "lower end, after the fee", "after_fee_high": "upper end, after the fee",
         "by_lender_low": "lower end of the 95% interval with whole lenders redrawn", "by_lender_high": "upper end of the 95% interval with whole lenders redrawn"}


def shown(column: str, value: float) -> str:
    return fmt_points(value) if column == "cost" else fmt_pct(value)


def positions(cube: pd.DataFrame, what: str, names: list[str]) -> np.ndarray:
    """Each row's group, unsubsidized loans only. A missing value is the last group where there is one for it."""
    g = cube[what].to_numpy().astype(int)
    missing = len(names) - 1 if names[-1].startswith("no ") else -1
    return np.where(cube.subsidized.to_numpy() != 0, -1, np.where(g < 0, missing, g))


def edge(position: np.ndarray) -> np.ndarray:
    """The lowest rate of a band, or ABOVE_ALL for no band."""
    return np.append(config.RATE_EDGES, ABOVE_ALL)[np.where(np.asarray(position) < 0, len(config.RATE_EDGES), position)]


def points_by_year(deals: pd.DataFrame, cube: pd.DataFrame, draws: int, **how) -> dict:
    """The peak and the break-even for the deals of each year, with redraws of that year's deals."""
    out = {}
    for year, some in deals.groupby("sale_year"):
        at = some.index.to_numpy()
        part = cube[cube["at"].isin(at)].copy()
        part["at"] = np.searchsorted(at, part["at"].to_numpy())
        cash = follow(some.reset_index(drop=True), part, positions(part, "rate_band", RATE_NAMES), RATE_NAMES)
        peak, level = turning_points(cash, **how)
        w = redraws(np.zeros(len(some)), draws, config.SEED + int(year))
        peaks, levels = turning_points(cash, w, **how)
        out[int(year)] = {"deals": len(some), "loans": int(cash.loans.sum()), "peak": int(np.atleast_1d(peak)[0]), "break_even": int(np.atleast_1d(level)[0]),
                          "peaks": peaks, "levels": levels, "returns": after_losses(cash, **how), "usable": cash.loans.sum(0) >= config.MIN_BAND_LOANS,
                          "treasury": float(np.average(cash.yardstick, weights=cash.out.sum(1)))}
    return out


def one_cell(sample: pd.DataFrame, cube: pd.DataFrame, at: np.ndarray) -> tuple[pd.DataFrame, pd.DataFrame, np.ndarray]:
    """Some of the deals and their rows of the cube, numbered from zero, and which rows those were."""
    mine = np.isin(cube["at"].to_numpy(), at)
    return sample.loc[at].reset_index(drop=True), cube[mine].assign(at=np.searchsorted(at, cube["at"].to_numpy()[mine])), mine


def averaged(cells: pd.DataFrame, draws: int) -> tuple[float, float, float]:
    """The weighted average of some cells' gaps, and its 95% interval when whole lenders are redrawn."""
    names, at = np.unique(cells.lender, return_inverse=True)
    times = np.random.default_rng(config.SEED + 19).multinomial(len(names), np.full(len(names), 1 / len(names)), draws)[:, at] * cells.weight.to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        low, high = interval(times @ cells.gap.to_numpy() / times.sum(1))
    return float(np.average(cells.gap, weights=cells.weight)), float(low), float(high)


def inside_lender_and_year(sample: pd.DataFrame, cube: pd.DataFrame, group: np.ndarray, groups: int, best: int, draws: int = config.RETURN_DRAWS, **how) -> dict:
    """Each band's return less the best band's among one lender's deals of one year, so neither who the lender is nor when the
    deal was sold can make the difference. Averaged over the cells with enough loans in both, by the balance in the band."""
    rows = []
    for (lender, _), part in sample.groupby(["lender", "sale_year"]):
        some, mine, which = one_cell(sample, cube, part.index.to_numpy())
        cash = follow(some, mine, group[which], list(range(groups)))
        enough = cash.loans.sum(0) >= config.MIN_BAND_LOANS
        if enough[best]:
            got = after_losses(cash, **how)
            rows += [{"lender": lender, "band": b, "gap": got[b] - got[best], "weight": cash.out[:, b].sum()} for b in np.flatnonzero(enough) if np.isfinite(got[b] - got[best])]
    cells = pd.DataFrame(rows, columns=["lender", "band", "gap", "weight"])
    out = {"cells": np.bincount(cells.band.to_numpy(int), minlength=groups), **{k: np.full(groups, np.nan) for k in ("gap", "low", "high")}}
    for b, some in cells.groupby("band"):
        out["gap"][b], out["low"][b], out["high"][b] = averaged(some, draws)
    return out


def grid(sample: pd.DataFrame, cube: pd.DataFrame, group: np.ndarray, columns: int) -> tuple[np.ndarray, ...]:
    """Loans, return, net loss and Treasury yield for each column of one row of a table."""
    cash = follow(sample, cube, group, list(range(columns)))
    with np.errstate(divide="ignore", invalid="ignore"):
        return cash.loans.sum(0), after_losses(cash), (cash.lost - cash.came_back).sum(0) / cash.out.sum(0), treasury(cash)


def same_rate(sample: pd.DataFrame, cube: pd.DataFrame, weights: np.ndarray) -> dict | None:
    """What a better score was worth at the same rate: the return on loans with good scores less the return
    on loans with low ones, in each rate band that has 1,000 of both, averaged over those bands."""
    B, edges = len(RATE_NAMES), np.asarray(config.SCORE_EDGES)
    rate, score = positions(cube, "rate_band", RATE_NAMES), cube.score_band.to_numpy().astype(int)
    floor, ceiling = edges[score], np.append(edges[1:], 10_000)[score]
    side = np.where(score < 0, -1, np.where(floor >= config.GOOD_SCORE, 1, np.where(ceiling <= config.SUBPRIME_BELOW, 0, -1)))
    cash = follow(sample, cube, np.where((rate >= 0) & (side >= 0), side * B + rate, -1), list(range(2 * B)))
    counts = cash.loans.sum(0).reshape(2, B)
    usable = (counts >= config.MIN_BAND_LOANS).all(0)
    if not usable.any():
        return None

    def gap(returned: np.ndarray) -> np.ndarray:
        """The average over the bands a draw has. A draw with none gives no number."""
        apart = (returned[..., B:] - returned[..., :B])[..., usable]
        there = np.isfinite(apart)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(there, apart, 0).sum(axis=-1) / there.sum(axis=-1)

    low, high = interval(gap(after_losses(cash, weights)))
    out = {"gap": float(gap(after_losses(cash))), "low": float(low), "high": float(high), "bands": int(usable.sum()), "loans": int(counts[:, usable].sum())}
    if "lender" in sample:                                       # the same with whole lenders redrawn
        low, high = interval(gap(after_losses(cash, redraw_lenders(sample.lender.to_numpy(), len(weights)))))
        out |= {"by_lender_low": float(low), "by_lender_high": float(high)}
    once = after_losses(cash)
    return out | {"by_loans": float(np.average((once[B:] - once[:B])[usable], weights=counts.sum(0)[usable]))}


def same_rate_inside(sample: pd.DataFrame, cube: pd.DataFrame, draws: int) -> dict | None:
    """The same difference among one lender's loans at one rate in its deals of one year, averaged over those cells by the
    number of loans compared. Neither who the lender is nor the year can make it."""
    B, edges, rows = len(RATE_NAMES), np.asarray(config.SCORE_EDGES), []
    rate, score = positions(cube, "rate_band", RATE_NAMES), cube.score_band.to_numpy().astype(int)
    floor, ceiling = edges[score], np.append(edges[1:], 10_000)[score]
    side = np.where(score < 0, -1, np.where(floor >= config.GOOD_SCORE, 1, np.where(ceiling <= config.SUBPRIME_BELOW, 0, -1)))
    group = np.where((rate >= 0) & (side >= 0), side * B + rate, -1)
    for (lender, _), part in sample.groupby(["lender", "sale_year"]):
        some, mine, which = one_cell(sample, cube, part.index.to_numpy())
        cash = follow(some, mine, group[which], list(range(2 * B)))
        counts, got = cash.loans.sum(0).reshape(2, B), after_losses(cash).reshape(2, B)
        rows += [{"lender": lender, "gap": got[1, b] - got[0, b], "weight": counts[:, b].sum()} for b in np.flatnonzero((counts >= config.MIN_BAND_LOANS).all(0)) if np.isfinite(got[:, b]).all()]
    if not rows:
        return None
    cells = pd.DataFrame(rows)
    gap, low, high = averaged(cells, draws)
    return {"gap": gap, "low": low, "high": high, "cells": len(cells), "below": float((cells.gap < 0).mean()), "loans": int(cells.weight.sum())}


def same_rate_by_lender(sample: pd.DataFrame, cube: pd.DataFrame, draws: int) -> dict[str, dict]:
    """`same_rate` inside each lender with enough deals, so no difference between lenders can cause it."""
    out = {}
    for name in sorted(set(sample.lender_name)):
        at = np.flatnonzero(sample.lender_name == name)
        if len(at) < ENOUGH_DEALS:
            continue
        place = pd.Series(range(len(at)), index=at)
        mine = cube[cube["at"].isin(at)]
        got = same_rate(sample.iloc[at].reset_index(drop=True), mine.assign(at=mine["at"].map(place)), redraws(np.zeros(len(at)), draws, config.SEED + 11))
        if got is not None:
            out[name] = got
    return out


def lean(found: dict[str, dict]) -> dict[str, list[str]]:
    """Names by which side of zero their 95% interval lies on."""
    return {"less": [n for n, r in found.items() if r["high"] < 0], "more": [n for n, r in found.items() if r["low"] > 0], "unclear": [n for n, r in found.items() if r["low"] <= 0 <= r["high"]]}


FLAT = 0.01                                      # bands within a point of the best one are called flat
ENOUGH_DEALS = 10                                # a lender needs this many deals before redrawing them says anything


def flat_stretch(returned: np.ndarray, usable: np.ndarray) -> tuple[int, int]:
    """The first and last of the bands around the best one that returned within a point of it."""
    at = np.where(usable, returned, -np.inf)
    first = last = int(np.argmax(at))
    floor = at[first] - FLAT
    while first > 0 and at[first - 1] >= floor:
        first -= 1
    while last < len(at) - 1 and at[last + 1] >= floor:
        last += 1
    return first, last


def listed(names: list[str]) -> str:
    """Names for a sentence."""
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names) or "none"


def lender_checks(sample: pd.DataFrame, cube: pd.DataFrame, weights: np.ndarray, draws: int) -> dict:
    """Does the best rate depend on one lender? The return by rate band without each lender in turn. And
    inside each lender, its loans above the flat stretch against its own loans in the best band. A lender with
    enough loans of both kinds and too few deals is only named, with its two returns."""
    rate, lenders = positions(cube, "rate_band", RATE_NAMES), sample.lender_name.to_numpy()
    cash = follow(sample, cube, rate, RATE_NAMES)

    def by_band(keep: np.ndarray) -> np.ndarray:
        enough = keep.astype(float) @ cash.loans >= config.MIN_BAND_LOANS
        return np.where(enough, after_losses(cash, keep.astype(float)[None])[0], np.nan)

    whole = by_band(np.ones(len(sample)))
    usable = np.isfinite(whole)
    best, top = int(np.nanargmax(whole)), int(np.flatnonzero(usable)[-1])
    first, last = flat_stretch(whole, usable)
    out = {"best": best, "top": top, "first": first, "last": last, "return": whole, "without": {}, "within": {}, "few": {}}
    for name in sorted(set(lenders)):
        got = by_band(lenders != name)
        if np.isfinite(got).any():
            out["without"][name] = {"best": int(np.nanargmax(got)), "return": got}
    held = pd.Series(cash.out[:, top]).groupby(lenders).sum()
    name = held.idxmax()
    out["top_lender"], out["top_share"] = name, float(held[name] / held.sum())
    if name in out["without"]:
        low, high = interval(after_losses(cash, weights * (lenders != name)[None])[:, top])
        out["without"][name] |= {"low": float(low), "high": float(high)}
    pairs = follow(sample, cube, np.where(rate == best, 0, np.where(rate > last, 1, -1)), ["best", "above"])
    own = redraws(lenders, draws, config.SEED + 7)
    for name in sorted(set(lenders)):
        mine = (lenders == name)[None].astype(float)
        held_by = int((pairs.out[mine[0] > 0] > 0).all(axis=1).sum())             # its deals with loans on both sides
        if ((mine @ pairs.loans)[0] < config.MIN_BAND_LOANS).any():
            continue
        at_best, above = after_losses(pairs, mine)[0]
        if held_by < ENOUGH_DEALS:
            out["few"][name] = {"best": float(at_best), "above": float(above), "deals": held_by}
            continue
        many = after_losses(pairs, own * mine)
        low, high = interval(many[:, 1] - many[:, 0])
        out["within"][name] = {"best": float(at_best), "above": float(above), "gap": float(above - at_best), "low": float(low), "high": float(high),
                               "loans": int((mine @ pairs.loans)[0, 1]), "deals": held_by}
    return out


def register_lender_checks(add, got: dict) -> dict:
    """What `lender_checks` found, for the registry and the site."""
    best, top, first, last, whole = (got[k] for k in ("best", "top", "first", "last", "return"))
    floor = lambda j: config.RATE_EDGES[j] if j < len(config.RATE_EDGES) else ABOVE_ALL
    stretch = lambda returned: returned[first:last + 1]
    add("all.flat_from", floor(first), fmt_pct(floor(first), 0), "where the flat stretch starts: the bands around the best one that returned within a point of it")
    add("all.flat_to", floor(last + 1), fmt_pct(floor(last + 1), 0), "where the flat stretch ends")
    add("all.flat_low", float(np.nanmin(stretch(whole))), fmt_pct(np.nanmin(stretch(whole))), "lowest return in the flat stretch"), add("all.flat_high", float(np.nanmax(stretch(whole))), fmt_pct(np.nanmax(stretch(whole))), "highest return in the flat stretch")
    add("without.count", len(got["without"]), fmt_int(len(got["without"])), "lenders left out in turn")
    same = sum(r["best"] == best for r in got["without"].values())
    add("without.same_best", same, fmt_int(same), "lenders without which the best band stays the same")
    for name, r in got["without"].items():
        add(f"without.{slug(name)}.best_band", RATE_NAMES[r["best"]], RATE_NAMES[r["best"]], f"rate band with the highest return, without {name}")
        if r["return"][top] == r["return"][top]:
            add(f"without.{slug(name)}.top_band_return", float(r["return"][top]), fmt_pct(r["return"][top]), f"return at {RATE_NAMES[top]}, without {name}")
    big, share = got["top_lender"], got["top_share"]
    add("top_lender.name", big, big, f"the lender with the most money lent at {RATE_NAMES[top]}"), add("top_lender.share", share, fmt_pct(share, 0), "its share of that money")
    site = {"name": big, "share": share, "return": None}
    if big in got["without"]:
        r, note = got["without"][big], f"without {big}"
        one = lambda key, value, text: add(f"top_lender.without.{key}", float(value), fmt_pct(value), f"{text}, {note}")
        add("top_lender.without.best_band", RATE_NAMES[r["best"]], RATE_NAMES[r["best"]], f"rate band with the highest return, {note}")
        one("best_band_return", r["return"][r["best"]], "its return"), one("same_band_return", r["return"][best], f"return at {RATE_NAMES[best]}")
        one("flat_low", np.nanmin(stretch(r["return"])), "lowest return in the same stretch"), one("flat_high", np.nanmax(stretch(r["return"])), "highest return in the same stretch")
        if r["return"][top] == r["return"][top]:
            one("top_band_return", r["return"][top], f"return at {RATE_NAMES[top]}"), one("top_band_return_low", r["low"], "lower end of the 95% interval"), one("top_band_return_high", r["high"], "upper end of the 95% interval")
        site["return"] = [round(float(x), config.PLACES) if x == x else None for x in r["return"]]
    what = f"return on loans above {fmt_pct(floor(last + 1), 0)} less the return on the lender's own loans at {RATE_NAMES[best]}"
    add("within.count", len(got["within"]), fmt_int(len(got["within"])), f"lenders with 1,000 loans or more both above {fmt_pct(floor(last + 1), 0)} and at {RATE_NAMES[best]}, in {ENOUGH_DEALS} deals or more")
    add("within.enough_deals", ENOUGH_DEALS, fmt_int(ENOUGH_DEALS), "deals a lender needs to be counted there")
    for kind, names in lean(got["within"]).items():
        add(f"within.{kind}", len(names), fmt_int(len(names)), f"lenders whose high-rate loans returned {'neither clearly more nor less' if kind == 'unclear' else f'clearly {kind}'}")
        add(f"within.{kind}_names", listed(names), listed(names), "those lenders")
    add("within.few", len(got["few"]), fmt_int(len(got["few"])), f"lenders with that many loans of both kinds in fewer than {ENOUGH_DEALS} deals"), add("within.few_names", listed(list(got["few"])), listed(list(got["few"])), "those lenders")
    for name, r in got["within"].items():
        for key in ("gap", "low", "high"):
            add(f"within.{slug(name)}.{key}", r[key], fmt_points(r[key]), {"gap": what, "low": "lower end of the 95% interval", "high": "upper end of the 95% interval"}[key])
    for name, r in (got["within"] | got["few"]).items():
        add(f"within.{slug(name)}.above", r["above"], fmt_pct(r["above"]), f"return on its loans above {fmt_pct(floor(last + 1), 0)}"), add(f"within.{slug(name)}.best", r["best"], fmt_pct(r["best"]), f"return on its loans at {RATE_NAMES[best]}")
        add(f"within.{slug(name)}.deals", r["deals"], fmt_int(r["deals"]), "its deals with loans both there and above that rate")
    return site


EARLY = (4, 6)                                   # the monthly files in which most late loans were bought back


def register_late_buybacks(add, sample: pd.DataFrame, cube: pd.DataFrame, rates: pd.DataFrame, whole: pd.Series) -> dict:
    """What lenders paid for loans that were 60 or more days late the month before, who did, when, and what the returns are
    without counting it at full price."""
    c = cube[(cube.subsidized == 0) & (cube.month > 0)] if "bought_late" in cube else cube[:0].assign(bought_late=0.0, bought_late_loans=0)
    paid = float(c.bought_late.sum())
    if not paid > 0:
        return {}
    name = sample.lender_name.to_numpy()[c["at"].to_numpy()]
    deals_with = lambda some: int(some.groupby("at").bought_late.sum().gt(0).sum())
    early = lambda some: float(some.bought_late[some.month.between(*EARLY)].sum() / some.bought_late.sum())
    note = "for loans 60 or more days late the month before the lender bought them back"
    add("late_buybacks.amount", paid, fmt_big(paid), f"paid at full price {note}, in the deals judged"), add("late_buybacks.loans", int(c.bought_late_loans.sum()), fmt_int(c.bought_late_loans.sum()), "loans bought back that way")
    add("late_buybacks.deals", deals_with(c), fmt_int(deals_with(c)), "deals where that happened"), add("late_buybacks.share", paid / float(c.repurchase.sum()), fmt_pct(paid / c.repurchase.sum(), 0), "share of all the money paid for loans bought back")
    add("late_buybacks.early", early(c), fmt_pct(early(c), 0), f"share of it paid in a deal's monthly files {EARLY[0]} to {EARLY[1]}")
    lenders, did = {}, [who for who in sorted(set(name)) if c.bought_late[name == who].sum() > 0]
    for who in did:
        some = c[name == who]
        got, loans = float(some.bought_late.sum()), int(some.bought_late_loans.sum())
        if loans < config.MIN_GROUP:                                       # in the totals, and too few to show by themselves
            continue
        lenders[who] = {"amount": got, "loans": loans, "deals": deals_with(some), "share": got / float(some.repurchase.sum()), "early": early(some)}
        key = f"late_buybacks.{slug(who)}"
        add(f"{key}.amount", got, fmt_big(got), f"{who}: paid at full price {note}"), add(f"{key}.deals", lenders[who]["deals"], fmt_int(lenders[who]["deals"]), "deals where that happened")
        add(f"{key}.loans", loans, fmt_int(loans), "loans bought back that way")
        add(f"{key}.share", lenders[who]["share"], fmt_pct(lenders[who]["share"], 0), "share of what it paid for loans bought back"), add(f"{key}.early", lenders[who]["early"], fmt_pct(lenders[who]["early"], 0), f"share of it paid in monthly files {EARLY[0]} to {EARLY[1]}")
    add("late_buybacks.lenders", len(did), fmt_int(len(did)), "lenders that did")
    top = pd.Series({k: v["amount"] for k, v in lenders.items()}).nlargest(2)
    add("late_buybacks.top_names", listed(list(top.index)), listed(list(top.index)), "the lenders that paid the most"), add("late_buybacks.top_share", float(top.sum() / paid), fmt_pct(top.sum() / paid, 0), "their share of it")
    late = "with those loans valued as late loans"
    add("late_buybacks.return", float(whole.late_valued), fmt_pct(whole.late_valued), f"yearly return after losses, {late}"), add("late_buybacks.less", float(whole["return"] - whole.late_valued), fmt_points(whole["return"] - whole.late_valued, 2), "points a year that takes off")
    bands = rates[rates.loans >= config.MIN_BAND_LOANS]
    best = bands.loc[bands.late_valued.idxmax()]
    add("late_buybacks.best_band", best.group, best.group, f"rate band with the highest return, {late}"), add("late_buybacks.best_band_return", float(best.late_valued), fmt_pct(best.late_valued), "its return")
    lost = (bands["return"] - bands.late_valued)
    most = bands.loc[lost.idxmax()]
    add("late_buybacks.most_band", most.group, most.group, "rate band where that takes off the most"), add("late_buybacks.most", float(lost.max()), fmt_points(lost.max()), "how much it takes off there")
    order = rates.set_index("group").late_valued.reindex(RATE_NAMES)
    return {"amount": paid, "lenders": lenders, "return": order.tolist(), "best_band": best.group}


def register_other_money(add, sample: pd.DataFrame, cash: Cash, by_lender: Cash, lenders: list[str]) -> dict:
    """Late fees and the like, which the returns leave out because the files don't say whose they are."""
    amount = float(cash.other.sum())
    if not amount > 0:
        return {}
    base, more = float(after_losses(cash)[0]), float(after_losses(cash, others=True)[0])
    add("other_money.amount", amount, fmt_big(amount), "other money the files show, mostly late fees, in the deals judged"), add("other_money.return", more, fmt_pct(more), "yearly return after losses with it counted")
    add("other_money.more", more - base, fmt_points(more - base, 2), "points a year that adds")
    gaps = dict(zip(lenders, after_losses(by_lender, others=True) - after_losses(by_lender)))
    for name, gap in gaps.items():
        if np.isfinite(gap):
            add(f"other_money.{slug(name)}.more", float(gap), fmt_points(gap, 2), f"{name}: points a year that adds")
    return {"amount": amount, "return": more}


def register_inside(add, sample: pd.DataFrame, cube: pd.DataFrame, best: int, draws: int) -> dict:
    """The gap between each rate band and the best one inside a lender's deals of one year, with late buybacks both ways."""
    group, out = positions(cube, "rate_band", RATE_NAMES), {}
    for label, how in (("", {}), ("late_", {"late_buybacks": True})):
        got = inside_lender_and_year(sample, cube, group, len(RATE_NAMES), best, draws, **how)
        out[label or "main"] = {k: [None if x != x else round(float(x), config.PLACES) for x in v] for k, v in got.items()}
        for b, name in enumerate(RATE_NAMES):
            if b == best or not got["cells"][b]:
                continue
            for k, note in (("gap", f"its return less that of {RATE_NAMES[best]}, inside one lender's deals of one year" + (", with loans bought back late valued as late loans" if label else "")), ("low", "lower end of the 95% interval with whole lenders redrawn"), ("high", "upper end")):
                add(f"inside.{slug(name)}.{label}{k}", float(got[k][b]), fmt_points(got[k][b]), note)
            add(f"inside.{slug(name)}.{label}size", abs(float(got["gap"][b])), fmt_points(abs(got["gap"][b])), "the size of that gap")
            if not label:
                add(f"inside.{slug(name)}.cells", int(got["cells"][b]), fmt_int(got["cells"][b]), f"lenders and years with 1,000 loans both there and at {RATE_NAMES[best]}")
    return out


def with_buybacks(deals: pd.DataFrame, cube: pd.DataFrame) -> pd.DataFrame:
    """The deals with what their lender paid for loans it had already charged off counted as recoveries. The
    reports give it by deal and month and not by loan, so it goes where the deal's recoveries went."""
    scale = deals.recovery_scale.fillna(1.0).to_numpy(float)
    back = np.bincount(cube["at"].to_numpy(), cube.recovery.to_numpy(float), len(deals)) * scale
    more = np.divide(deals.bought_after_loss.to_numpy(float), back, out=np.zeros(len(deals)), where=back > 0)
    return deals.assign(recovery_scale=scale * (1 + more))


def moved(points: dict, first: int, last: int) -> dict:
    """How far the peak and the break-even moved between two years, in rate, with the 95% interval."""
    a, b, out = points[first], points[last], {}
    for name, draws in (("peak", "peaks"), ("break_even", "levels")):
        gap = edge(b[draws]) - edge(a[draws])
        low, high = interval(gap)
        out[name] = {"from": float(edge(a[name])), "to": float(edge(b[name])), "change": float(edge(b[name]) - edge(a[name])), "low": float(low), "high": float(high),
                     "moved": bool(low > 0 or high < 0)}
    return out


def run(res: Results, deals: pd.DataFrame, draws: int = config.RETURN_DRAWS, bonds: pd.DataFrame | None = None) -> dict:
    """Every table of question 1. Returns what the site draws and registers every number in it. `bonds` lists each deal's
    bonds with their rates, to set beside what the loans returned."""
    sample = eligible(deals)
    names = list(sample.deal)
    res.drop_prefix("pricing.")
    source = "pricing.run"
    add = lambda key, value, text, note="": res.add(f"pricing.{key}", value, text, source, note)
    out: dict = {"cuts": {}}
    scores, values = load_cube("cash_rate_score", names), load_cube("cash_rate_ltv", names)
    every, by_lender = redraws(np.zeros(len(sample)), draws), redraw_lenders(sample.lender.to_numpy(), draws)
    lenders = [x for x in dict.fromkeys(deals.sort_values("lender").lender_name) if x in set(sample.lender_name)]
    years = sorted(int(y) for y in sample.sale_year.unique())
    unsub = scores.subsidized.to_numpy() == 0
    by_deal = {"lender": (sample.lender_name.map(lenders.index).to_numpy(), lenders, sample.lender_name.to_numpy()),
               "year": (sample.sale_year.map(years.index).to_numpy(), [str(y) for y in years], sample.sale_year.to_numpy())}
    jobs = [(cut, scores if t == "cash_rate_score" else values, None, n, every) for cut, (t, _, n) in CUTS.items()]
    jobs += [(cut, scores, np.where(unsub, g[scores["at"].to_numpy()], -1), n, redraws(strata, draws)) for cut, (g, n, strata) in by_deal.items()]
    for cut, cube, group, names_, weights in jobs:
        group = positions(cube, CUTS[cut][1], names_) if group is None else group
        cash = follow(sample, cube, group, names_)
        t = table(cash, names_, weights, by_lender if cut in ("rate", "score") else None)
        if cut == "lender":
            lender_cash = cash
        t = t[t.loans > 0]
        out["cuts"][cut] = t.astype(object).where(t.notna(), None).to_dict("records")
        for r in t.to_dict("records"):
            key = f"{cut}.{slug(r['group'])}"
            add(f"{key}.loans", int(r["loans"]), fmt_int(r["loans"]), "loans")
            add(f"{key}.deals", int(r["deals"]), fmt_int(r["deals"]), "deals")
            if r["balance"] == r["balance"]:
                add(f"{key}.balance", float(r["balance"]), fmt_big(r["balance"]), "balance at cutoff")
            for column, note in SHOWN.items():
                if column in r and r[column] == r[column]:
                    add(f"{key}.{column}", float(r[column]), shown(column, r[column]), note)
    # All unsubsidized loans together.
    together = follow(sample, scores, np.where(unsub, 0, -1), ["all"])
    whole = table(together, ["all"], every, by_lender).iloc[0]
    out["all"] = {k: (None if v != v else v) for k, v in whole.to_dict().items()}
    for column, note in SHOWN.items():
        if whole[column] == whole[column]:
            add(f"all.{column}", float(whole[column]), shown(column, whole[column]), note)
    add("all.loans", int(whole.loans), fmt_int(whole.loans), "unsubsidized loans"), add("all.deals", len(sample), fmt_int(len(sample)), "deals judged")
    add("all.balance", float(whole.balance), fmt_big(whole.balance), "balance at cutoff")
    # Whose loans these are.
    part = {r["group"]: r["balance"] / whole.balance for r in out["cuts"]["lender"]}
    for name, share in part.items():
        add(f"lender.{slug(name)}.share", float(share), fmt_pct(share, 0), "share of the balance judged")
    if set(SANTANDER) <= set(part):
        both = float(sum(part[n] for n in SANTANDER))
        add("Santander.share", both, fmt_pct(both, 0), "share of the balance judged in Santander's two programs")
    # Loans bought back late, both ways, and the money the returns leave out.
    out["late_buybacks"] = register_late_buybacks(add, sample, scores, pd.DataFrame(out["cuts"]["rate"]), whole)
    out["other_money"] = register_other_money(add, sample, together, lender_cash, lenders)
    if bonds is not None and len(mine := bonds[bonds.deal.isin(sample.deal) & bonds.rate.notna()]):
        rate = float(np.average(mine.rate, weights=mine.original))
        add("bonds.rate", rate, fmt_pct(rate), "average interest rate on the bonds of the deals judged, weighted by their first balances"), add("bonds.deals", mine.deal.nunique(), fmt_int(mine.deal.nunique()), "deals whose bond rates were read")
    # The same with the money lenders paid for loans they had already charged off.
    paid = sample.bought_after_loss.to_numpy(float)
    if (paid > 0).any():
        counted = with_buybacks(sample, scores)
        again = float(after_losses(follow(counted, scores, np.where(unsub, 0, -1), ["all"]))[0])
        got = {"amount": float(paid.sum()), "deals": int((paid > 0).sum()), "return": again, "more": again - float(whole["return"]), "lenders": {}}
        note = "with what the lender paid for loans it had already charged off counted as recoveries"
        add("buybacks.amount", got["amount"], fmt_big(got["amount"]), "paid by lenders for loans they had already charged off, in the deals judged"), add("buybacks.deals", got["deals"], fmt_int(got["deals"]), "deals where that happened")
        add("buybacks.return", again, fmt_pct(again), f"yearly return after losses, {note}"), add("buybacks.more", got["more"], fmt_points(got["more"], 2), "points a year that adds")
        for name in sorted(set(sample.lender_name[paid > 0])):
            some = (sample.lender_name == name).to_numpy()
            one = np.where(unsub & some[scores["at"].to_numpy()], 0, -1)
            a, b = (float(after_losses(follow(t, scores, one, ["all"]))[0]) for t in (sample, counted))
            got["lenders"][name] = {"return": a, "counted": b}
            add(f"buybacks.{slug(name)}.return", b, fmt_pct(b), f"{name}: yearly return after losses, {note}"), add(f"buybacks.{slug(name)}.more", b - a, fmt_points(b - a, 2), "points a year that adds")
        out["buybacks"] = got
    # The band with the highest return, and the highest band with enough loans to say something about.
    bands = [r for r in out["cuts"]["rate"] if r["loans"] >= config.MIN_BAND_LOANS]
    best, top = max(bands, key=lambda r: r["return"]), bands[-1]
    out["best_band"], out["top_band"] = best["group"], top["group"]
    ends = [*config.RATE_EDGES, ABOVE_ALL][RATE_NAMES.index(best["group"]) + 1]
    add("all.best_band_ceiling", ends, fmt_pct(ends, 0), "where the rate band with the highest return ends")
    for name, r, note in (("best_band", best, "rate band with the highest return after losses"), ("top_band", top, "highest rate band with 1,000 loans or more")):
        add(f"all.{name}", r["group"], r["group"], note), add(f"all.{name}_floor", config.RATE_EDGES[RATE_NAMES.index(r["group"])], fmt_pct(config.RATE_EDGES[RATE_NAMES.index(r["group"])], 0), "its lowest rate"), add(f"all.{name}_return", float(r["return"]), fmt_pct(r["return"]), "its return"), add(f"all.{name}_loss", float(r["loss_share"]), fmt_pct(r["loss_share"]), "its net loss")
    # The same bands without each lender, and inside each lender.
    out["inside"] = register_inside(add, sample, scores, RATE_NAMES.index(best["group"]), draws)
    checks = lender_checks(sample, scores, every, draws)
    out["without_top_lender"], out["within"], out["flat"] = register_lender_checks(add, checks), checks["within"], [checks["first"], checks["last"]]
    # Rate band by credit score, and rate band by lender.
    B = len(RATE_NAMES)
    rate, score = positions(scores, "rate_band", RATE_NAMES), positions(scores, "score_band", CUTS["score"][2])
    one_score = lambda i: grid(sample, scores, np.where(score == i, rate, -1), B)

    def one_lender(i: int) -> tuple[np.ndarray, ...]:
        some, mine, which = one_cell(sample, scores, np.flatnonzero(by_deal["lender"][0] == i))
        return grid(some, mine, rate[which], B)
    for what, one, rows in (("score_by_rate", one_score, CUTS["score"][2]), ("lender_by_rate", one_lender, lenders)):
        count, got, loss, safe = (np.array(x) for x in zip(*(one(i) for i in range(len(rows)))))
        enough = count >= config.MIN_BAND_LOANS
        out[what] = {"rows": rows, "columns": RATE_NAMES, "loans": [[int(n) if n >= config.MIN_GROUP else None for n in a] for a in count], "return": [[round(float(x), config.PLACES) if s and x == x else None for x, s in zip(a, b)] for a, b in zip(got, enough)],
                     "loss": [[round(float(x), config.PLACES) if s and x == x else None for x, s in zip(a, b)] for a, b in zip(loss, enough)],
                     "treasury": [[round(float(x), config.PLACES) if s and x == x else None for x, s in zip(a, b)] for a, b in zip(safe, enough)]}
        for i, a in enumerate(rows):
            for j, b in enumerate(RATE_NAMES):
                if enough[i, j] and got[i, j] == got[i, j]:
                    add(f"{what}.{slug(a)}.{slug(b)}.return", float(got[i, j]), fmt_pct(got[i, j]), "yearly return after losses")
                    add(f"{what}.{slug(a)}.{slug(b)}.loss", float(loss[i, j]), fmt_pct(loss[i, j]), "net loss, share of balance at cutoff")
    if (same := same_rate(sample, scores, every)) is not None:
        note = f"return on scores of {config.GOOD_SCORE} and up less scores under {config.SUBPRIME_BELOW} at the same rate, averaged over rate bands, points a year"
        for key, value in (("gap", same["gap"]), ("low", same["low"]), ("high", same["high"]), ("size", abs(same["gap"]))):
            add(f"same_rate.{key}", value, fmt_points(value), note if key == "gap" else {"size": "its size without the sign", "low": "lower end of the 95% interval", "high": "upper end of the 95% interval"}[key])
        add("same_rate.bands", same["bands"], fmt_int(same["bands"]), "rate bands with 1,000 loans on both sides"), add("same_rate.loans", same["loans"], fmt_int(same["loans"]), "loans compared")
        for key, text in (("by_lender_low", "lower end of the 95% interval with whole lenders redrawn"), ("by_lender_high", "upper end"), ("by_loans", "the same, with each rate band counted by its loans")):
            add(f"same_rate.{key}", same[key], fmt_points(same[key], 1), text)
        if (cells := same_rate_inside(sample, scores, draws)) is not None:
            same["inside"] = cells
            for key, text in (("gap", "the same difference among one lender's loans at one rate in its deals of one year, averaged by loans"), ("low", "lower end of the 95% interval with whole lenders redrawn"), ("high", "upper end")):
                add(f"same_rate.inside.{key}", cells[key], fmt_points(cells[key], 1), text)
            add("same_rate.inside.size", abs(cells["gap"]), fmt_points(abs(cells["gap"]), 1), "its size without the sign"), add("same_rate.inside.cells", cells["cells"], fmt_int(cells["cells"]), "lenders, years and rate bands compared")
            add("same_rate.inside.below", cells["below"], fmt_pct(cells["below"], 0), "share of those where better scores returned less")
        out["same_rate"] = same
    if inside := same_rate_by_lender(sample, scores, draws):
        add("same_rate.lenders.count", len(inside), fmt_int(len(inside)), f"lenders with {ENOUGH_DEALS} deals or more and 1,000 loans on both sides in some rate band")
        for kind, names in lean(inside).items():
            add(f"same_rate.lenders.{kind}", len(names), fmt_int(len(names)), f"lenders where better scores returned {'neither clearly more nor less' if kind == 'unclear' else f'clearly {kind}'} at the same rate")
            add(f"same_rate.lenders.{kind}_names", listed(names), listed(names), "those lenders")
        for name, got in inside.items():
            for key in ("gap", "low", "high"):
                add(f"same_rate.lenders.{slug(name)}.{key}", got[key], fmt_points(got[key]), {"gap": f"{name}: the same difference inside its own deals", "low": "lower end of the 95% interval", "high": "upper end of the 95% interval"}[key])
            add(f"same_rate.lenders.{slug(name)}.bands", got["bands"], fmt_int(got["bands"]), "rate bands compared")
        out["same_rate_lenders"] = inside
    # Where higher rates stop paying, by year of sale.
    out["by_year"], out["moved"] = {}, {}
    both = [y for y in config.COMPARED_YEARS if y in years]
    samples = {"": sample}
    if len(both) == 2:
        same = set(sample.lender[sample.sale_year == both[0]]) & set(sample.lender[sample.sale_year == both[1]])
        samples[".same_lenders"] = sample[sample.lender.isin(same) & sample.sale_year.isin(both)]
        out["same_lenders"] = sorted(set(sample.lender_name[sample.lender.isin(same)]))
        add("moved.same_lenders.count", len(same), fmt_int(len(same)), f"lenders with deals in both {both[0]} and {both[1]}")
    late = {"late_buybacks": True} if out["late_buybacks"] else None
    for how in ({}, {"fee": True}, *([late, late | {"fee": True}] if late else [])):
        for label, some in samples.items():
            label += (".late_valued" if "late_buybacks" in how else "") + (".after_fee" if "fee" in how else "")
            points = points_by_year(some, scores, draws, **how)
            years_out = {}
            for y, p in points.items():
                (pl, ph), (bl, bh) = interval(edge(p["peaks"])), interval(edge(p["levels"]))
                years_out[y] = {"deals": p["deals"], "loans": p["loans"], "treasury": p["treasury"], "peak": p["peak"], "peak_low": float(pl), "peak_high": float(ph),
                                "break_even": p["break_even"], "break_even_low": float(bl), "break_even_high": float(bh),
                                "returns": [round(float(x), config.PLACES) if u and x == x else None for x, u in zip(p["returns"], p["usable"])]}
                key = f"year_points{label}.{y}"
                add(f"{key}.peak", RATE_NAMES[p["peak"]], RATE_NAMES[p["peak"]], "rate band with the highest return after losses")
                add(f"{key}.peak_return", float(p["returns"][p["peak"]]), fmt_pct(p["returns"][p["peak"]]), "its return")
                add(f"{key}.break_even", float(edge(p["break_even"])), "none" if p["break_even"] < 0 else fmt_pct(edge(p["break_even"]), 0),
                    "rate from which every band returned less than the Treasury yield")
                add(f"{key}.treasury", p["treasury"], fmt_pct(p["treasury"]), "2-year Treasury yield, weighted by balance")
                add(f"{key}.deals", p["deals"], fmt_int(p["deals"]), "deals judged")
                for j, (x, u) in enumerate(zip(p["returns"], p["usable"])):
                    if u and x == x:
                        add(f"{key}.{slug(RATE_NAMES[j])}", float(x), fmt_pct(x), "yearly return after losses")
            out["by_year"][label or "main"] = years_out
            if len(both) == 2:
                m = moved(points, *both)
                out["moved"][label or "main"] = m
                for what, v in m.items():
                    for k in ("change", "low", "high"):
                        add(f"moved{label}.{what}.{k}", v[k], fmt_points(v[k], 0), f"{both[1]} less {both[0]}, percentage points of rate")
                    add(f"moved{label}.{what}.answer", v["moved"], "yes" if v["moved"] else "no", "does the 95% interval leave out zero")
    out["years"], out["rate_bands"], out["rate_edges"] = years, RATE_NAMES, list(config.RATE_EDGES)
    return out
