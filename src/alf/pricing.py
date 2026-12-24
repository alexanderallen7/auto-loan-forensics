"""Question 1: did the interest rate cover the losses? (docs/plan.md, section 7)

Follow the cash. For each group of loans, the balance at cutoff is money out, and interest, principal and
recoveries are money back. The yearly return after losses is the rate that makes the two worth the same.
Deals start on different days, so each month's cash is put at its true age: a payment 1.4 months after the
cutoff is split between months 1 and 2, which moves no money and keeps its average date.
"""
from __future__ import annotations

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
    money = [c for c in ("balance", "late_balance", "interest", "principal", "recovery", "repurchase", "chargeoff", "adjustment", "promised") if c in cube]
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

    col = lambda name: c[name].to_numpy(float)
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
                charged_off=whole(col("charged_off_loans")), promised=at_cutoff(col("promised")))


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
                flat(cash.interest), flat(cash.lost), flat(cash.came_back), np.ones(1), flat(cash.tail_loss), flat(cash.tail_left), yardstick, flat(cash.charged_off), flat(cash.promised))


def worth(cash: Cash, weights: np.ndarray, how: str = "main", fee: bool = False, scaled: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Money out and money back for each draw and group. `weights` is shaped (draws, deals)."""
    w = np.atleast_2d(weights).astype(float)
    G, D = cash.out.shape[1], cash.out.shape[0]
    total = lambda x: w @ x
    cube = lambda x: (w @ x.reshape(D, -1)).reshape(len(w), G, AGES)
    rec = cash.recovered if scaled else cash.recovered / cash.raw_scale[:, None, None]
    back_total = cash.came_back if scaled else cash.came_back / cash.raw_scale[:, None]
    back = cube(cash.paid) + cube(rec)
    if fee:
        back -= cube(cash.fee)
    with np.errstate(divide="ignore", invalid="ignore"):
        recovery_rate = np.nan_to_num(total(back_total) / total(cash.lost), nan=0.0, posinf=0.0)
        loss_per_dollar = np.nan_to_num(total(cash.tail_loss) / total(cash.tail_left), nan=0.0, posinf=0.0)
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


def interval(values: np.ndarray, level: float = 0.95) -> tuple[np.ndarray, np.ndarray]:
    edge = (1 - level) / 2 * 100
    with np.errstate(invalid="ignore"):
        return np.nanpercentile(values, edge, axis=0), np.nanpercentile(values, 100 - edge, axis=0)


def table(cash: Cash, names: list[str], weights: np.ndarray | None = None) -> pd.DataFrame:
    """Everything reported for a cut: the return before and after the fee with its interval, the
    yardstick, the brackets, and the plain totals beside it."""
    share = lambda x: x / np.where(cash.out.sum(0) > 0, cash.out.sum(0), np.nan)
    rows = pd.DataFrame({"group": names, "deals": (cash.out > 0).sum(0), "loans": cash.loans.sum(0).astype(int), "balance": cash.out.sum(0),
                         "charged": share(cash.promised.sum(0)), "return": after_losses(cash), "cost": np.nan, "after_fee": after_losses(cash, fee=True), "treasury": treasury(cash),
                         "all_open_paid": after_losses(cash, how="high"), "open_marked_down": after_losses(cash, how="low"),
                         "recoveries_unscaled": after_losses(cash, scaled=False), "interest_share": share(cash.interest.sum(0)),
                         "loss_share": share((cash.lost - cash.came_back).sum(0)), "charged_off_share": cash.charged_off.sum(0) / np.maximum(cash.loans.sum(0), 1),
                         "recovery_rate": cash.came_back.sum(0) / np.where(cash.lost.sum(0) > 0, cash.lost.sum(0), np.nan)})
    rows["cost"] = rows["charged"] - rows["return"]
    if weights is not None:
        rows["return_low"], rows["return_high"] = interval(after_losses(cash, weights))
        rows["after_fee_low"], rows["after_fee_high"] = interval(after_losses(cash, weights, fee=True))
    rows.loc[rows.loans < config.MIN_GROUP, [c for c in rows if c not in ("group", "deals", "loans")]] = np.nan
    return rows


def turning_points(cash: Cash, weights: np.ndarray | None = None, fee: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """For each draw: the rate band with the highest return, and the lowest band from which that band and
    every higher one returned less than the Treasury yield (-1 when there is none). Only bands with at
    least 1,000 loans in the deals as they are count."""
    usable = cash.loans.sum(0) >= config.MIN_BAND_LOANS
    rate = after_losses(cash, weights, fee=fee)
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
         "recoveries_unscaled": "return with recoveries as filed", "return_low": "lower end of the 95% interval", "return_high": "upper end of the 95% interval",
         "after_fee_low": "lower end, after the fee", "after_fee_high": "upper end, after the fee"}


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


def points_by_year(deals: pd.DataFrame, cube: pd.DataFrame, draws: int, fee: bool = False) -> dict:
    """The peak and the break-even for the deals of each year, with redraws of that year's deals."""
    out = {}
    for year, some in deals.groupby("sale_year"):
        at = some.index.to_numpy()
        part = cube[cube["at"].isin(at)].copy()
        part["at"] = np.searchsorted(at, part["at"].to_numpy())
        cash = follow(some.reset_index(drop=True), part, positions(part, "rate_band", RATE_NAMES), RATE_NAMES)
        peak, level = turning_points(cash, fee=fee)
        w = redraws(np.zeros(len(some)), draws, config.SEED + int(year))
        peaks, levels = turning_points(cash, w, fee=fee)
        out[int(year)] = {"deals": len(some), "loans": int(cash.loans.sum()), "peak": int(np.atleast_1d(peak)[0]), "break_even": int(np.atleast_1d(level)[0]),
                          "peaks": peaks, "levels": levels, "returns": after_losses(cash, fee=fee), "usable": cash.loans.sum(0) >= config.MIN_BAND_LOANS,
                          "treasury": float(np.average(cash.yardstick, weights=cash.out.sum(1)))}
    return out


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
    gap = lambda returned: np.nanmean((returned[..., B:] - returned[..., :B])[..., usable], axis=-1)
    low, high = interval(gap(after_losses(cash, weights)))
    return {"gap": float(gap(after_losses(cash))), "low": float(low), "high": float(high), "bands": int(usable.sum()), "loans": int(counts[:, usable].sum())}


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


def run(res: Results, deals: pd.DataFrame, draws: int = config.RETURN_DRAWS) -> dict:
    """Every table of question 1. Returns what the site draws and registers every number in it."""
    sample = eligible(deals)
    names = list(sample.deal)
    res.drop_prefix("pricing.")
    source = "pricing.run"
    add = lambda key, value, text, note="": res.add(f"pricing.{key}", value, text, source, note)
    out: dict = {"cuts": {}}
    scores, values = load_cube("cash_rate_score", names), load_cube("cash_rate_ltv", names)
    every = redraws(np.zeros(len(sample)), draws)
    lenders = [x for x in dict.fromkeys(deals.sort_values("lender").lender_name) if x in set(sample.lender_name)]
    years = sorted(int(y) for y in sample.sale_year.unique())
    unsub = scores.subsidized.to_numpy() == 0
    by_deal = {"lender": (sample.lender_name.map(lenders.index).to_numpy(), lenders, sample.lender_name.to_numpy()),
               "year": (sample.sale_year.map(years.index).to_numpy(), [str(y) for y in years], sample.sale_year.to_numpy())}
    jobs = [(cut, scores if t == "cash_rate_score" else values, None, n, every) for cut, (t, _, n) in CUTS.items()]
    jobs += [(cut, scores, np.where(unsub, g[scores["at"].to_numpy()], -1), n, redraws(strata, draws)) for cut, (g, n, strata) in by_deal.items()]
    for cut, cube, group, names_, weights in jobs:
        group = positions(cube, CUTS[cut][1], names_) if group is None else group
        t = table(follow(sample, cube, group, names_), names_, weights)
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
    whole = table(follow(sample, scores, np.where(unsub, 0, -1), ["all"]), ["all"], every).iloc[0]
    out["all"] = {k: (None if v != v else v) for k, v in whole.to_dict().items()}
    for column, note in SHOWN.items():
        if whole[column] == whole[column]:
            add(f"all.{column}", float(whole[column]), shown(column, whole[column]), note)
    add("all.loans", int(whole.loans), fmt_int(whole.loans), "unsubsidized loans"), add("all.deals", len(sample), fmt_int(len(sample)), "deals judged")
    add("all.balance", float(whole.balance), fmt_big(whole.balance), "balance at cutoff")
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
    for name, r, note in (("best_band", best, "rate band with the highest return after losses"), ("top_band", top, "highest rate band with 1,000 loans or more")):
        add(f"all.{name}", r["group"], r["group"], note), add(f"all.{name}_floor", config.RATE_EDGES[RATE_NAMES.index(r["group"])], fmt_pct(config.RATE_EDGES[RATE_NAMES.index(r["group"])], 0), "its lowest rate"), add(f"all.{name}_return", float(r["return"]), fmt_pct(r["return"]), "its return"), add(f"all.{name}_loss", float(r["loss_share"]), fmt_pct(r["loss_share"]), "its net loss")
    # Rate band by credit score, and rate band by lender.
    S, B = len(SCORE_NAMES) + 1, len(RATE_NAMES)
    rate, score = positions(scores, "rate_band", RATE_NAMES), positions(scores, "score_band", CUTS["score"][2])
    lender = np.where(unsub, by_deal["lender"][0][scores["at"].to_numpy()], -1)
    for what, row, rows in (("score_by_rate", score, CUTS["score"][2]), ("lender_by_rate", lender, lenders)):
        cash = follow(sample, scores, np.where((rate >= 0) & (row >= 0), row * B + rate, -1), [f"{a}|{b}" for a in rows for b in RATE_NAMES])
        count, got = cash.loans.sum(0).reshape(len(rows), B), after_losses(cash).reshape(len(rows), B)
        loss = ((cash.lost - cash.came_back).sum(0) / np.where(cash.out.sum(0) > 0, cash.out.sum(0), np.nan)).reshape(len(rows), B)
        enough = count >= config.MIN_BAND_LOANS
        out[what] = {"rows": rows, "columns": RATE_NAMES, "loans": count.astype(int).tolist(), "return": [[round(float(x), 5) if s and x == x else None for x, s in zip(a, b)] for a, b in zip(got, enough)],
                     "loss": [[round(float(x), 5) if s and x == x else None for x, s in zip(a, b)] for a, b in zip(loss, enough)]}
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
        out["same_rate"] = same
    # Where higher rates stop paying, by year of sale.
    out["by_year"], out["moved"] = {}, {}
    both = [y for y in config.COMPARED_YEARS if y in years]
    samples = {"": sample}
    if len(both) == 2:
        same = set(sample.lender[sample.sale_year == both[0]]) & set(sample.lender[sample.sale_year == both[1]])
        samples[".same_lenders"] = sample[sample.lender.isin(same) & sample.sale_year.isin(both)]
        out["same_lenders"] = sorted(set(sample.lender_name[sample.lender.isin(same)]))
        add("moved.same_lenders.count", len(same), fmt_int(len(same)), f"lenders with deals in both {both[0]} and {both[1]}")
    for fee in (False, True):
        for label, some in samples.items():
            label += ".after_fee" if fee else ""
            points = points_by_year(some, scores, draws, fee)
            years_out = {}
            for y, p in points.items():
                (pl, ph), (bl, bh) = interval(edge(p["peaks"])), interval(edge(p["levels"]))
                years_out[y] = {"deals": p["deals"], "loans": p["loans"], "treasury": p["treasury"], "peak": p["peak"], "peak_low": float(pl), "peak_high": float(ph),
                                "break_even": p["break_even"], "break_even_low": float(bl), "break_even_high": float(bh),
                                "returns": [round(float(x), 5) if u and x == x else None for x, u in zip(p["returns"], p["usable"])]}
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
