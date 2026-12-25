"""What the deals still reporting will go on to lose (docs/plan.md, section 9, open deals).

The method needs three small things, so a weekly job can run it without the loan history:

  the state     a deal's balance by credit score band and by how late the loans are, in one month
  the table     how much of a balance in each such group was lost over the months that followed, estimated
                from every start month whose outcome was public on the day the table was made
  two ratios    how the lender's deals, and the deal itself, have done against the table lately

The forecast is the losses reported so far plus the table's losses ahead, times both ratios after each is
pulled toward one. The three settings (how far back the table looks and how hard each ratio is pulled) are
picked on dates before 2024 and scored on dates after. The benchmark is a development factor: what deals in
the same credit group went on to lose from the same age, per dollar lost by then.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes, foresight, pricing
from .ingest import deal_months as D
from .ingest import loans as L
from .ingest.deal_months import period_of
from .results import Results, fmt_int, fmt_num, fmt_pct, fmt_points, fmt_signed

ENDS = np.array((0, *cubes.STRETCHES))              # months ahead at which each stretch ends
AGES = (12, 24, 36, 48)                             # deal ages, in months, that split the table
GROUPS = ("subprime", "near-prime", "prime")
BANDS, BUCKETS, STAGES, PARTS = 10, 5, len(AGES) + 1, len(cubes.STRETCHES)
PULL = 5e6                                          # dollars of balance that pull a group's cell toward all groups
WINDOWS = (24, 48, 999)                             # how many months of start dates the table looks back over
WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
LIMITS = (0.25, 4.0)
YEAR = 12


@dataclass
class State:
    """Balances by group for a set of deal-months. `row` says which deal-month each balance belongs to."""
    row: np.ndarray
    band: np.ndarray                                # 0 is no score
    bucket: np.ndarray
    balance: np.ndarray                             # dollars
    group: np.ndarray                               # one per deal-month from here on
    stage: np.ndarray
    written: np.ndarray                             # charge-offs over the last 12 months, dollars


@dataclass
class Table:
    loss: np.ndarray                                # group x band x bucket x stage x stretch, share of the balance written off
    back: np.ndarray                                # the same for recoveries on those loans
    late_back: np.ndarray                           # group x stage x stretch: recoveries on loans written off already, over a year's charge-offs
    held: np.ndarray                                # shaped like `loss`: the balances behind each rate, dollars


def stage_of(age) -> np.ndarray:
    return np.searchsorted(AGES, np.asarray(age), side="right")


def expected(t: Table, s: State) -> np.ndarray:
    """Net loss in dollars, added up to the end of each stretch ahead. One row per deal-month, first column zero."""
    n = len(s.group)
    g, k = s.group[s.row], s.stage[s.row]
    rate = t.loss[g, s.band, s.bucket, k] - t.back[g, s.band, s.bucket, k]
    parts = np.stack([np.bincount(s.row, rate[:, j] * s.balance, minlength=n) for j in range(PARTS)], axis=1)
    parts -= t.late_back[s.group, s.stage] * s.written[:, None]
    return np.concatenate([np.zeros((n, 1)), np.cumsum(parts, axis=1)], axis=1)


def at(path: np.ndarray, months) -> np.ndarray:
    """A path from `expected`, read at any number of months ahead."""
    months = np.broadcast_to(np.asarray(months, float), (len(path),))
    j = np.clip(np.searchsorted(ENDS, months, side="left"), 1, PARTS)
    share = np.clip((months - ENDS[j - 1]) / (ENDS[j] - ENDS[j - 1]), 0, 1)
    i = np.arange(len(path))
    return path[i, j - 1] + share * (path[i, j] - path[i, j - 1])


# ------------------------------------------------------------------------------------ the history
@dataclass
class History:
    names: list[str]
    lender: np.ndarray
    group: np.ndarray
    pool: np.ndarray
    first_period: np.ndarray                        # the period of month 1
    first_months: np.ndarray
    book: dict[str, foresight.Deal]
    # The rest comes from the loan files, and the weekly job does without it.
    late: pd.DataFrame | None = None                # deal (position), month, band, bucket, balance
    off: np.ndarray | None = None                   # deal x month: charge-offs, dollars. Month 0 is the cutoff
    scale: np.ndarray | None = None                 # deal x month: recoveries in the reports over those in the loan files, as far as that month
    starts: State | None = None                     # every third month of every deal
    start_deal: np.ndarray | None = None
    start_month: np.ndarray | None = None
    lost: np.ndarray | None = None                  # aligned with starts.balance, by stretch. Recoveries here are the loan files' own
    back: np.ndarray | None = None
    late_lost: np.ndarray | None = None             # by start and stretch, on loans written off before the start
    late_back: np.ndarray | None = None


def both_out(deal: str, d: foresight.Deal, first_period: int, first_months: int) -> np.ndarray:
    """The day each month's report and its loan file were both public."""
    t = pq.read_table(L.FILES / f"{deal}.parquet", columns=["period", "filed", "role"]).to_pandas()
    filed = t[t.role == "month"].groupby("period").filed.max()
    files = np.array([filed.get(first_period + age - first_months, dt.date.min) for age in d.age], "datetime64[D]")
    return np.maximum.accumulate(np.maximum(d.filed, files))


def load(deals: pd.DataFrame) -> History:
    deals = deals[deals.credit_group.notna()].sort_values("deal").reset_index(drop=True)
    late, ahead, scale = [], [], []
    for i, r in enumerate(deals.itertuples()):
        a = pq.read_table(cubes.OUT / "late" / f"{r.deal}.parquet").to_pandas()
        b = pq.read_table(cubes.OUT / "ahead" / f"{r.deal}.parquet").to_pandas()
        late.append(a.assign(deal=i)), ahead.append(b.assign(deal=i))
        ours = a[a.month > 0].groupby("month").recovery.sum() / 100
        told = pq.read_table(D.DEAL_MONTHS / f"{r.deal}.parquet", columns=["period", "recovered"]).to_pandas()
        told = told.assign(month=told.period - r.first_period + 1).set_index("month").recovered
        shared = [m for m in ours.index if m in told.index]
        scale.append(pd.Series(D.running_scale([told[m] for m in shared], [ours[m] for m in shared]), shared, float))
    late, ahead = pd.concat(late, ignore_index=True), pd.concat(ahead, ignore_index=True)
    off = np.zeros((len(deals), int(late.month.max()) + 1))
    np.add.at(off, (late.deal.to_numpy(), late.month.to_numpy(int)), late.chargeoff.to_numpy(float) / 100)
    late = late[late.bucket >= 0]
    late = pd.DataFrame({"deal": late.deal, "month": late.month.astype(int), "band": late.score_band.astype(int) + 1, "bucket": late.bucket.astype(int),
                         "loans": late.loans, "balance": late.balance / 100}).reset_index(drop=True)
    group = np.array([GROUPS.index(g) for g in deals.credit_group])
    told = foresight.load(deals)
    book = {r.deal: replace(told[r.deal], filed=both_out(r.deal, told[r.deal], r.first_period, r.first_months)) for r in deals.itertuples() if r.deal in told}
    h = History(list(deals.deal), deals.lender.to_numpy(str), group, deals["pool"].to_numpy(float), deals.first_period.to_numpy(int), deals.first_months.to_numpy(int),
                book, late, off, np.array([s.reindex(range(off.shape[1])).ffill().fillna(1.0) for s in scale]))
    at_start = late[late.month % cubes.EVERY == 0]
    keys = at_start[["deal", "month"]].drop_duplicates().reset_index(drop=True)
    h.start_deal, h.start_month = keys.deal.to_numpy(), keys.month.to_numpy()
    h.starts = state(h, h.start_deal, h.start_month)
    place = {k: i for i, k in enumerate(zip(h.starts.row, h.starts.band, h.starts.bucket))}
    row = {k: i for i, k in enumerate(zip(h.start_deal, h.start_month))}
    h.lost, h.back = np.zeros((len(h.starts.row), PARTS)), np.zeros((len(h.starts.row), PARTS))
    h.late_lost, h.late_back = np.zeros((len(keys), PARTS)), np.zeros((len(keys), PARTS))
    ahead = ahead[ahead.stretch < PARTS]
    for d, m, band, bucket, j, lost, back in zip(ahead.deal, ahead.start, ahead.score_band, ahead.bucket, ahead.stretch, ahead.chargeoff, ahead.recovery):
        r = row[d, m]
        if bucket < 0:
            h.late_lost[r, j] += lost / 100                       # a returned loan's charge-off, taken back
            h.late_back[r, j] += back / 100
        else:
            i = place[r, band + 1, bucket]
            h.lost[i, j] += lost / 100
            h.back[i, j] += back / 100
    return h


def age_at(h: History, deal: np.ndarray, month: np.ndarray) -> np.ndarray:
    return np.where(month > 0, month - 1 + h.first_months[deal], 0)


def state(h: History, deal: np.ndarray, month: np.ndarray) -> State:
    """The state of some deals at some months."""
    want = pd.DataFrame({"deal": deal, "month": month, "row": np.arange(len(deal))})
    got = want.merge(h.late, on=["deal", "month"], how="inner").sort_values(["row", "band", "bucket"])
    run = np.concatenate([np.zeros((len(h.names), 1)), np.cumsum(h.off, axis=1)], axis=1)
    written = run[deal, month + 1] - run[deal, np.maximum(month + 1 - YEAR, 0)]
    return State(got.row.to_numpy(), got.band.to_numpy(), got.bucket.to_numpy(), got.balance.to_numpy(float), h.group[deal], stage_of(age_at(h, deal, month)), written)


def due(day: dt.date) -> int:
    """The last month whose reports should be out by a day: they are filed in the middle of the next month."""
    return period_of(day) - (1 if day.day >= 21 else 2)


def last_public(h: History, day: dt.date) -> np.ndarray:
    """For each deal, the last month that had been filed by a day. A deal that had ended by then loses nothing more, so every month due counts."""
    out = np.zeros(len(h.names), int)
    for i, name in enumerate(h.names):
        if (d := h.book.get(name)) is not None and (age := d.seen(day)) > 0:
            out[i] = due(day) if d.ended and age >= d.last else h.first_period[i] + age - h.first_months[i]
    return out


def scales(h: History, day: dt.date) -> np.ndarray:
    """For each deal, the recoveries its reports had shown by a day over those its loan files show to the same month."""
    month = np.clip(last_public(h, day) - h.first_period + 1, 0, h.scale.shape[1] - 1)
    return h.scale[np.arange(len(h.names)), month]


def fit(h: History, day: dt.date, window: int) -> Table:
    """The table, from every start month whose stretch had ended, and been filed, by a day."""
    s, scale = h.starts, scales(h, day)[h.start_deal][:, None]
    begin = (h.first_period[h.start_deal] + h.start_month - 1)[:, None]
    ok = (begin + ENDS[1:] <= last_public(h, day)[h.start_deal][:, None]) & (begin + ENDS[1:] > due(day) - window)
    use = ok[s.row]
    shape = (len(GROUPS), BANDS, BUCKETS, STAGES)
    cell = np.ravel_multi_index((s.group[s.row], s.band, s.bucket, s.stage[s.row]), shape)
    add = lambda x: np.stack([np.bincount(cell, x[:, j] * use[:, j], minlength=np.prod(shape)) for j in range(PARTS)], axis=1).reshape(*shape, PARTS)
    held, lost, back = add(np.repeat(s.balance[:, None], PARTS, axis=1)), add(h.lost), add(h.back * scale[s.row])
    rates = []
    for x in (lost, back):
        with np.errstate(invalid="ignore", divide="ignore"):
            by_bucket = x.sum((0, 1, 3)) / held.sum((0, 1, 3))                                        # bucket x stretch
            by_bucket = np.nan_to_num(by_bucket)[None, :, None, :]
            everyone = (x.sum(0) + PULL * by_bucket) / (held.sum(0) + PULL)                           # band x bucket x stage x stretch
            rates.append((x + PULL * everyone[None]) / (held + PULL))
    place = np.ravel_multi_index((s.group, s.stage), (len(GROUPS), STAGES))
    total = lambda x: np.stack([np.bincount(place, x[:, j] * ok[:, j], minlength=len(GROUPS) * STAGES) for j in range(PARTS)], axis=1).reshape(len(GROUPS), STAGES, PARTS)
    base, got = total(np.repeat(s.written[:, None], PARTS, axis=1)), total(h.late_back * scale - h.late_lost)
    with np.errstate(invalid="ignore", divide="ignore"):
        late_back = np.where(base > 0, got / base, 0.0)
    return Table(rates[0], rates[1], late_back, held)


# ------------------------------------------------------------------------------- forecasts on a day
def reported(d: foresight.Deal, age: int, pool: float) -> float | None:
    got = d.at(age) if age > 0 else 0.0
    return None if got is None else got * pool


def ratio(actual: np.ndarray, hoped: np.ndarray) -> float:
    a, e = float(np.sum(actual)), float(np.sum(hoped))
    return float(np.clip(a / e, *LIMITS)) if e > 0 else 1.0


def pull(r, weight: float):
    return 1 + weight * (np.asarray(r) - 1)


def on(h: History, day: dt.date) -> pd.DataFrame:
    """Every deal still reporting on a day, with its month then."""
    rows = []
    for i, name in enumerate(h.names):
        d = h.book.get(name)
        if d is None:
            continue
        seen = d.seen(day)
        if seen < 1 or d.ended and seen >= d.last or d.at(seen) is None:
            continue
        rows.append({"deal": i, "name": name, "age": seen, "month": seen + 1 - h.first_months[i], "net": d.at(seen)})
    return pd.DataFrame(rows)


def lately(h: History, day: dt.date, deal: np.ndarray, month: np.ndarray) -> np.ndarray:
    """Which start months the lender's ratio covers: their next 12 months were public, and ended within the last two years."""
    begin = h.first_period[deal] + month - 1
    return (begin + YEAR <= last_public(h, day)[deal]) & (begin + YEAR > due(day) - 2 * YEAR)


def year_before(month: np.ndarray) -> np.ndarray:
    """The start month a deal's own ratio runs from: about a year back, or the cutoff when the deal is younger."""
    return np.maximum(month - YEAR, 0) // cubes.EVERY * cubes.EVERY


def ratios(h: History, now: pd.DataFrame, ds: np.ndarray, ms: np.ndarray, hoped: np.ndarray, before: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How each deal's lender, and the deal itself, have done against the table. `hoped` is what the table expected
    of the start months (ds, ms) over 12 months, and `before` what it expected of each deal since `year_before`."""
    age = age_at(h, ds, ms)
    actual = np.array([(b - a) if (a := reported(h.book[h.names[d]], x, h.pool[d])) is not None and (b := reported(h.book[h.names[d]], x + YEAR, h.pool[d])) is not None else np.nan
                       if h.names[d] in h.book else np.nan for d, x in zip(ds, age)])
    good = np.isfinite(actual)
    deal = now.deal.to_numpy()
    by_lender = {}
    for who in set(h.lender[deal]):
        some = good & (h.lender[ds] == who)
        by_lender[who] = ratio(actual[some], hoped[some])
    lender = np.array([by_lender[w] for w in h.lender[deal]])
    age_then = age_at(h, deal, year_before(now.month.to_numpy()))
    own = np.array([h.book[n].at(a) - (h.book[n].at(b) if b > 0 else 0.0) if b == 0 or h.book[n].at(b) is not None else np.nan for n, a, b in zip(now.name, now.age, age_then)]) * h.pool[deal]
    itself = np.array([ratio(np.array([a]), np.array([e])) if np.isfinite(a) else 1.0 for a, e in zip(own, before)])
    return lender, itself


def paths(h: History, day: dt.date, window: int, now: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each deal in `now`: the table's losses ahead, and the lender's and the deal's ratio to the table."""
    t = fit(h, day, window)
    deal, month = now.deal.to_numpy(), now.month.to_numpy()
    some, then = lately(h, day, h.start_deal, h.start_month), year_before(month)
    ds, ms = h.start_deal[some], h.start_month[some]
    hoped = at(expected(t, state(h, ds, ms)), YEAR)
    before = at(expected(t, state(h, deal, then)), now.age.to_numpy() - age_at(h, deal, then))
    return expected(t, state(h, deal, month)), *ratios(h, now, ds, ms, hoped, before)


def combine(now: pd.DataFrame, pool: np.ndarray, ahead: np.ndarray, lender: np.ndarray, itself: np.ndarray, w: float, v: float) -> np.ndarray:
    """Cumulative net loss, share of the pool, at the end of each stretch ahead."""
    f = pull(lender, w)
    return now.net.to_numpy()[:, None] + ahead / pool[:, None] * (f * pull(itself / f, v))[:, None]


def developed(h: History, day: dt.date, now: pd.DataFrame, months: int) -> np.ndarray:
    """The benchmark: losses so far, times what deals in the same credit group grew by from this age on."""
    out = []
    for r in now.itertuples():
        top = bottom = 0.0
        for i, name in enumerate(h.names):
            d = h.book.get(name)
            if d is not None and h.group[i] == h.group[r.deal] and i != r.deal and (b := d.at(r.age + months, day)) is not None and (a := d.at(r.age, day)) is not None:
                top, bottom = top + b * h.pool[i], bottom + a * h.pool[i]
        out.append(r.net * top / bottom if bottom > 0 else np.nan)
    return np.array(out)


# ------------------------------------------------------------------------------------ the backtest
PICK_DAYS = tuple(dt.date(y, m, 1) for y in range(2019, 2023) for m in (1, 7) if (y, m) >= (2019, 7))
TEST_FROM = dt.date(2024, 1, 1)
END = int(ENDS[-1])                                 # far enough ahead that a deal has ended
LOOK = {12: "12 months later", 24: "24 months later", END: "at the end"}
SOON = (3, 6)                                       # nearer dates, for the running score of stored forecasts
YOUNGEST = 3                                        # a deal needs this many months of results


def settled(h: History, day: dt.date, now: pd.DataFrame, months: int) -> np.ndarray:
    """What each deal had really lost so many months later, where that is known today."""
    return np.array([v if (v := h.book[r.name].at(r.age + months)) is not None else np.nan for r in now.itertuples(index=False)], float)


def test_days(h: History) -> list[dt.date]:
    newest = max(d.filed[-1] for d in h.book.values()).astype(object)
    days = [dt.date(y, m, 1) for y in range(TEST_FROM.year, newest.year + 1) for m in (1, 7)]
    return [d for d in days if d >= TEST_FROM and (newest - d).days > 380]


def choose(h: History) -> tuple[dict, list[dict]]:
    """The settings with the lowest average miss 12 months ahead, on the early dates."""
    misses: dict[tuple, list] = {}
    for day in PICK_DAYS:
        now = on(h, day)
        now = now[now.age >= YOUNGEST].reset_index(drop=True) if len(now) else now
        if now.empty:
            continue
        actual, pool = settled(h, day, now, YEAR), h.pool[now.deal]
        for window in WINDOWS:
            got = paths(h, day, window, now)
            for w in WEIGHTS:
                for v in WEIGHTS:
                    f = at(combine(now, pool, *got, w, v), YEAR)
                    misses.setdefault((window, w, v), []).append(np.abs(f - actual))
    grid = [{"window": k[0], "lender": k[1], "deal": k[2], "miss": float(np.nanmean(np.concatenate(m)))} for k, m in misses.items()]
    return min(grid, key=lambda g: g["miss"]), grid


def backtest(h: History, chosen: dict, days: list[dt.date] | None = None) -> pd.DataFrame:
    """One row per date, deal and months ahead: the forecast, the benchmark and what happened."""
    out = []
    for day in days or test_days(h):
        now = on(h, day)
        now = now[now.age >= YOUNGEST].reset_index(drop=True)
        ahead_, lender, itself = paths(h, day, chosen["window"], now)
        path = combine(now, h.pool[now.deal], ahead_, lender, itself, chosen["lender"], chosen["deal"])
        for months in LOOK:
            out.append(pd.DataFrame({"day": day, "deal": now.name, "lender": h.lender[now.deal], "group": [GROUPS[g] for g in h.group[now.deal]], "age": now.age, "net": now.net,
                                     "months": months, "forecast": at(path, months), "benchmark": developed(h, day, now, months), "actual": settled(h, day, now, months)}))
    return pd.concat(out, ignore_index=True)


# ------------------------------------------------------------------------------- the range around a forecast
FLOOR = 0.001                                       # misses are measured against the losses still to come plus a tenth of a point of the pool
ENOUGH = 20                                         # a date needs this many deals of an age to help set the range


def yet(net, forecast) -> np.ndarray:
    """What a miss is measured against."""
    return np.maximum(np.asarray(forecast, float) - np.asarray(net, float), 0) + FLOOR


def spread(rows: pd.DataFrame) -> dict[int, list[list[float]]]:
    """How far losses came in from the forecast on the worst past date, for deals in their first year and for older ones.

    Deals tend to miss together, so the dates count and not the deals: the range holds for eight deals in ten on
    every past date by itself. Its low end is the lowest 10th percentile of any date, its high end the highest 90th."""
    out = {}
    for months, part in rows[rows.actual.notna()].reset_index(drop=True).groupby("months"):
        miss, young = ((part.actual - part.forecast) / yet(part.net, part.forecast)), part.age <= YEAR
        ends = lambda some: [some.quantile(0.1), some.quantile(0.9)]
        def worst(some: pd.Series) -> list | None:
            days = [ends(x) for _, x in some.groupby(part.day) if len(x) >= ENOUGH]
            return [min(d[0] for d in days), max(d[1] for d in days)] if days else None
        out[int(months)] = [[float(x) for x in worst(miss[own]) or worst(miss) or ends(miss)] for own in (young, ~young)]
    return out


def band(age, net, forecast, pairs, before=None) -> tuple[np.ndarray, np.ndarray]:
    """The two ends of the range around a forecast. Its top never falls further out, and a pool can't have lost less than nothing."""
    low, high = np.asarray(pairs, float)[np.where(np.asarray(age) <= YEAR, 0, 1)].T
    net, forecast, size = np.asarray(net, float), np.asarray(forecast, float), yet(net, forecast)
    top = forecast + size * high
    return np.maximum(forecast + size * low, np.minimum(net, 0)), top if before is None else np.maximum(top, before)


def known(h: History, rows: pd.DataFrame, day: dt.date) -> pd.DataFrame:
    """The forecasts from before a day that had come due by then, with what their deals had lost."""
    past = rows[rows.day < day]
    actual = [h.book[r.deal].at(r.age + r.months, day) for r in past.itertuples(index=False)]
    return past.assign(actual=np.array([np.nan if v is None else v for v in actual], float)).dropna(subset=["actual"])


def held(h: History, rows: pd.DataFrame, days: list[dt.date]) -> dict[int, dict]:
    """How often losses fell inside a range drawn, on each of these days, only from forecasts that had come due by then."""
    out = []
    for day in days:
        ranges, now, top = spread(known(h, rows, day)), rows[rows.day == day].sort_values("deal"), None
        for months in (m for m in LOOK if m in ranges):
            part = now[now.months == months]
            low, top = band(part.age, part.net, part.forecast, ranges[months], top)
            out.append(part.assign(low=low, high=top))
    t = pd.concat(out).dropna(subset=["actual"])
    t = t.assign(above=t.actual > t.high, held=(t.actual >= t.low) & (t.actual <= t.high))
    return {int(m): {"forecasts": len(p), "held": float(p.held.mean()), "above": float(p.above.mean())} for m, p in t.groupby("months")}


def short_by(some: pd.DataFrame) -> float:
    """The share of the losses still to come that the forecasts left out. Below zero when they expected too much."""
    return float(1 - (some.forecast - some.net).sum() / (some.actual - some.net).sum())


def run(res: Results, deals: pd.DataFrame, draws: int = config.FORECAST_DRAWS) -> tuple[dict, History, dict]:
    """The settings, and how the forecasts did from 2024 on. Returns what the site shows, and what the live job needs."""
    res.drop_prefix("open.")
    add = lambda key, value, text, note="": res.add(f"open.{key}", value, text, "ahead.run", note)
    h = load(deals[deals.reconciles])
    chosen, grid = choose(h)
    add("settings.window", chosen["window"], "all" if chosen["window"] == max(WINDOWS) else fmt_int(chosen["window"]), "months of start dates the loss table looks back over")
    add("settings.lender", chosen["lender"], fmt_num(chosen["lender"], 2), "weight on the lender's ratio to the table")
    add("settings.deal", chosen["deal"], fmt_num(chosen["deal"], 2), "weight on the deal's own ratio")
    early, late = backtest(h, chosen, list(PICK_DAYS) + [dt.date(2023, 1, 1), dt.date(2023, 7, 1)]), backtest(h, chosen)
    quarter = deals.set_index("deal").sale_quarter
    out: dict = {"settings": chosen, "days": [str(d) for d in test_days(h)], "look": {}, "by_group": {}}
    for months, words in LOOK.items():
        some = late[(late.months == months) & late[["forecast", "benchmark", "actual"]].notna().all(axis=1)]
        if len(some) < 5:
            continue
        w = foresight.two_way(some.lender.to_numpy(str), quarter[some.deal].to_numpy(str), draws, config.SEED + 41)
        miss, other = (some.forecast - some.actual).abs().to_numpy(), (some.benchmark - some.actual).abs().to_numpy()
        low, high = pricing.interval(foresight._mean(w, miss - other))
        got = {"words": words, "forecasts": len(some), "deals": int(some.deal.nunique()), "miss": float(miss.mean()), "benchmark": float(other.mean()), "gap": float((miss - other).mean()),
               "gap_low": float(low), "gap_high": float(high), "bias": float((some.forecast - some.actual).mean()), "actual": float(some.actual.mean())}
        out["look"][str(months)] = got
        key = "end" if months == END else f"month{months}"
        add(f"{key}.forecasts", got["forecasts"], fmt_int(got["forecasts"]), f"forecasts scored {words}"), add(f"{key}.deals", got["deals"], fmt_int(got["deals"]), "deals among them")
        add(f"{key}.miss", got["miss"], fmt_points(got["miss"], 2), f"average miss {words}, points of the pool"), add(f"{key}.benchmark", got["benchmark"], fmt_points(got["benchmark"], 2), "the development factor's average miss")
        for part in ("gap", "gap_low", "gap_high"):
            add(f"{key}.{part}", got[part], fmt_signed(got[part]), "average miss less the benchmark's, with a 95% interval")
        add(f"{key}.bias", got["bias"], fmt_signed(got["bias"]), "average forecast less actual"), add(f"{key}.bias_size", abs(got["bias"]), fmt_points(abs(got["bias"]), 2), "the same without its sign"), add(f"{key}.actual", got["actual"], fmt_pct(got["actual"], 2), "average actual net loss")
        out["by_group"][str(months)] = {g: {"forecasts": len(p), "miss": float((p.forecast - p.actual).abs().mean()), "benchmark": float((p.benchmark - p.actual).abs().mean()), "short_by": short_by(p)} for g, p in some.groupby("group")}
        for g, p in out["by_group"][str(months)].items():
            add(f"{key}.{g}.forecasts", p["forecasts"], fmt_int(p["forecasts"]), f"forecasts scored {words}, {g} deals"), add(f"{key}.{g}.short_by", p["short_by"], fmt_pct(p["short_by"], 0), "share of the losses still to come that the forecasts left out")
    both = pd.concat([early, late], ignore_index=True)
    out["spread"], out["held"] = {str(k): v for k, v in spread(both).items()}, {str(k): v for k, v in held(h, both, test_days(h)).items()}
    key = lambda k: "end" if int(k) == END else f"month{k}"
    for k, pairs in out["spread"].items():
        for who, words, (low, high) in zip(("first_year", "later"), ("deals in their first year", "older deals"), pairs):
            add(f"spread.{key(k)}.{who}.low", low, fmt_num(low, 2), f"low end of the range for {words}: the miss, over the losses still to come plus 0.1 points"), add(f"spread.{key(k)}.{who}.high", high, fmt_num(high, 2), f"high end of the range for {words}")
    for k, got in out["held"].items():
        add(f"held.{key(k)}.share", got["held"], fmt_pct(got["held"], 0), "forecasts since 2024 whose losses fell inside a range drawn only from what was known on their day")
        add(f"held.{key(k)}.above", got["above"], fmt_pct(got["above"], 0), "losses came in above it"), add(f"held.{key(k)}.forecasts", got["forecasts"], fmt_int(got["forecasts"]), "forecasts checked")
    return out, h, chosen


def laid_out(h: History, day: dt.date, now: pd.DataFrame, ahead_: np.ndarray, lender: np.ndarray, itself: np.ndarray, chosen: dict, ranges: dict) -> pd.DataFrame:
    """One row per deal: the forecast at each number of months ahead, its range, and the benchmark, as shares of the pool."""
    path = combine(now, h.pool[now.deal], ahead_, lender, itself, chosen["lender"], chosen["deal"])
    out = pd.DataFrame({"made": day, "deal": now.name, "lender": h.lender[now.deal], "age": now.age, "month": now.month, "net": now.net, "lender_ratio": lender, "deal_ratio": itself})
    for months in ENDS[1:]:
        out[f"at_{months}"] = at(path, months)
    top = None
    for months in LOOK:
        out[f"low_{months}"], top = band(now.age, now.net, out[f"at_{months}"], ranges[str(months)], top)
        out[f"high_{months}"] = top
    for months in (*SOON, *LOOK):
        out[f"benchmark_{months}"] = developed(h, day, now, months)
    return out


def forecast(h: History, day: dt.date, chosen: dict, ranges: dict) -> pd.DataFrame:
    """A forecast for every deal still reporting on a day, as a share of the pool at cutoff."""
    now = on(h, day)
    return laid_out(h, day, now, *paths(h, day, chosen["window"], now), chosen, ranges)
