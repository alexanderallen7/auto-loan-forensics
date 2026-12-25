"""The deal model behind the Excel workbook, written in Python so that one can check the other.

The base case is what the deal's reports and loan files show, month by month, and for a deal still running
the forecast of docs/plan.md, section 9, for the months ahead. A scenario changes three things: how large the
losses are, how much of the recoveries comes in, and how fast loans are paid off early. Every other monthly
rate stays as it was, as a share of the balance the month began with.

The bonds are paid in the simplest order there is: the servicing fee, then interest on every class, then
principal from the top class down, with nothing going to the lender until every class is paid. The lender
buys the last loans once little is left, if that pays every bond in full, and the reserve account is added
then. Otherwise the pool runs on. Real deals differ. They let the lender take cash out once the cushion
reaches a target, draw on the reserve account in any month that falls short, and change the order when
losses get high. None of that is in the workbook, which says so. `cushion` and the `keep` of the functions
below measure what the first of these does: with them, bonds are paid down no faster than the trust's own
reports show.

Some cash reaches a trust from outside its loans: from Honda's yield supplement accounts, and what Exeter's
affiliate put into its 2022 deals. It counts in the month it came.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes
from .deals import month_end
from .ingest import deal_months as D
from .ingest import rules as R

MONTHS = 96                                        # rows in the workbook's monthly sheets
LATELY = 6                                         # past the last month on record, rates are the average of its last six
CALL = 0.10                                        # share of the pool left when a lender with no ended deals buys the rest
FORECAST_ENDS = (0, *cubes.STRETCHES)
FLOWS = ("regular", "payoffs", "charged_off", "other", "interest", "outside", "recovered")
APART = 0.0002                                     # a loan file opens on another day than the deal if its balance is this far from the pool's
# The loss levels behind the break-evens: the net loss each one would give, as a share of the pool, if a pool
# that loses more did not also shrink faster. The highest ones lose nearly everything in the first months.
LEVELS = (0, 0.005, 0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13, 0.14, 0.16, 0.18, 0.20, 0.22, 0.24, 0.26, 0.28, 0.30, 0.33, 0.36, 0.40, 0.45, 0.50, 0.60, 0.80, 1.0, 1.3, 2.0, 4.0)
BETWEEN = 9                                        # and as many more between the two levels the lowest class falls between


@dataclass(frozen=True)
class Scenario:
    name: str
    losses: float = 1.0                            # times the base case's charge-offs
    haircut: float = 0.0                           # share of the recoveries that does not come in
    payoffs: float = 1.0                           # times the base case's early payoffs


SCENARIOS = (Scenario("Base"), Scenario("Downside", 1.5, 0.10, 0.90), Scenario("Severe", 2.5, 0.25, 0.75))


# ------------------------------------------------------------------------------------ the base case
def history(row, paid_in: pd.DataFrame | None = None) -> pd.DataFrame:
    """One line for each month on record. Charge-offs are the ones the deal's reports give, and what came back
    is those less the change in the reports' running total of net losses, so the months add up to the number
    shown everywhere else. The loan files give the rest. In Santander's deals what came back includes what the
    lender paid for loans it had already charged off.

    The record ends with the last report. GM Financial's loan files come out a week before its reports, so its
    newest file can be a month ahead, and that month waits. A last month with a report and no loan file has no
    payments on record: it opens where the month before closed and gets interest at that month's rate.

    `paid_in` lists cash that came from outside the loans, by month and source: a yield supplement account, which
    pays every month, or the lender itself."""
    cash = pq.read_table(cubes.OUT / "cash_rate_score" / f"{row.deal}.parquet").to_pandas().groupby("month")[["balance", "interest", "principal", "recovery", "repurchase", "chargeoff"]].sum() / 100
    paid = pq.read_table(cubes.OUT / "paid" / f"{row.deal}.parquet").to_pandas().set_index("month").principal / 100
    cash = cash.reindex(range(int(cash.index.max()) + 1))
    cash["balance"] = cash.balance.ffill()
    cash = cash.fillna(0.0)
    paid = paid.reindex(cash.index).fillna(0.0)
    told = pq.read_table(D.DEAL_MONTHS / f"{row.deal}.parquet").to_pandas().set_index("period")
    out = pd.DataFrame({"month": cash.index[1:]})
    out["age"] = out.month - 1 + int(row.first_months)
    out["period"] = int(row.first_period) + out.month - 1
    at = lambda s: s.to_numpy(float)[1:]
    out["opening"], out["closing"] = cash.balance.to_numpy(float)[:-1], at(cash.balance)
    out["regular"], out["payoffs"] = at(cash.principal) - at(paid), at(paid) + at(cash.repurchase)
    said = lambda column: told[column].reindex(out.period).to_numpy(float)
    scale = float(row.recovery_scale) if pd.notna(row.recovery_scale) else 1.0
    gross, monthly, running = said("charged_off"), said("net_loss"), said("cum_net_loss")
    gross = np.where(np.isnan(gross), at(cash.chargeoff), gross)
    monthly = np.where(np.isnan(monthly), gross - at(cash.recovery) * scale, monthly)
    net, so_far = np.zeros(len(out)), 0.0
    for i in range(len(out)):                              # a month with no running total uses its own figure
        net[i] = monthly[i] if np.isnan(running[i]) else running[i] - so_far
        so_far += net[i]
    out["charged_off"], out["recovered"], out["interest"] = gross, gross - net, at(cash.interest)
    last = int(told.index.max())
    ends = out.iloc[-1]
    out = out[out.period <= last]
    if last > ends.period:
        gross, net, left = told.charged_off[last], told.cum_net_loss[last] - so_far, ends.closing
        out.loc[len(out)] = {"month": ends.month + last - ends.period, "age": ends.age + last - ends.period, "period": last, "opening": left, "closing": left - gross, "regular": 0.0, "payoffs": 0.0,
                             "charged_off": gross, "recovered": gross - net, "interest": left * ends.interest / ends.opening}
    out = out.astype({"month": int, "age": int, "period": int})
    from_source = {} if paid_in is None else {source: part.groupby("month").amount.sum() for source, part in paid_in.groupby("source")}
    account = from_source.get("account", pd.Series(dtype=float))
    if len(account) and len(account) != len(out):
        raise ValueError(f"{row.deal}: its supplement account is on record for {len(account)} months and its loans for {len(out)}")
    out["account"] = out.month.map(account).astype(float).fillna(0.0)
    out["outside"] = out.account + out.month.map(from_source.get("lender", pd.Series(dtype=float))).astype(float).fillna(0.0)
    out["source"] = "Reported"
    return finish(from_the_cutoff(out, row, told))


def from_the_cutoff(out: pd.DataFrame, row, told: pd.DataFrame) -> pd.DataFrame:
    """Month 1 with everything collected since the cutoff date. A deal can be cut off in the middle of a month, and
    its loan files start on the first of one. The principal is then what brings the pool at cutoff down to the
    month's closing balance, and the interest is what the first report says came in. World Omni's reports don't say,
    so there it is the loan files' interest for the days the report covers."""
    short = float(row.pool) - out.opening.iloc[0]
    if abs(short) <= APART * row.pool:
        return out
    first = told.sort_index().iloc[0]
    files = out[out.period <= first.name]                          # the first report can cover two months of the files
    got = first.interest
    if pd.isna(got):
        covered = (first.period_end - first.period_start).days + 1
        begins = month_end(int(row.first_period) - int(row.first_months))
        got = files.interest.sum() * covered / (month_end(int(first.name)) - begins).days
    out.loc[out.index[0], ["opening", "regular", "interest"]] += [short, short, got - files.interest.sum()]
    return out


def finish(t: pd.DataFrame) -> pd.DataFrame:
    """Cents, and whatever else moved the balance as its own column, so that every line adds up."""
    for c in ("opening", "closing", "account", *FLOWS):
        if c in t:
            t[c] = t[c].round(2)
    t["other"] = (t.opening - t.regular - t.payoffs - t.charged_off - t.closing).round(2)
    return t


@dataclass
class RunOff:
    """How pools shrink with age: average monthly rates by lender, or by credit group where too few deals have got there."""
    by: dict[str, dict[str, np.ndarray]]
    back: dict[str, float]                         # recoveries over charge-offs
    left: dict[str, float]                         # share of the pool left when a deal ends
    settles: dict[tuple[str, int], float]          # a supplement account's pay in months 2 to 7 over its first, as shares of the balance

    def of(self, row, what: str) -> np.ndarray:
        own, group = self.by[row.lender][what], self.by[row.credit_group][what]
        return np.where(np.isnan(own), group, own)

    def one(self, table: dict[str, float], row, otherwise: float) -> float:
        return table.get(row.lender, table.get(row.credit_group, otherwise))


def run_off(deals: pd.DataFrame, past: dict[str, pd.DataFrame], fewest: int = 3) -> RunOff:
    rows = pd.concat([h.assign(lender=r.lender, credit_group=r.credit_group) for r in deals.itertuples() if (h := past.get(r.deal)) is not None], ignore_index=True)
    rows = rows[(rows.age < MONTHS) & (rows.month > 1)]
    by, back = {}, {}
    for column in ("lender", "credit_group"):
        for name, part in rows.groupby(column):
            sums = part.groupby("age")[["opening", "regular", "payoffs", "interest"]].sum().reindex(range(MONTHS + 1))
            enough = part.groupby("age").size().reindex(range(MONTHS + 1)).fillna(0) >= fewest
            by[name] = {}
            for what in ("regular", "payoffs", "interest"):
                rate = (sums[what] / sums.opening).where(enough)
                by[name][what] = (rate.ffill().bfill() if column == "credit_group" else rate).to_numpy(float)
            if part.charged_off.sum() > 0:
                back[name] = float(np.clip(part.recovered.sum() / part.charged_off.sum(), 0, 0.9))
    paces = {}
    for r in deals.itertuples():
        h = past.get(r.deal)
        if h is not None and len(h) > 1 and h.account.iloc[0] > 0:
            share = (h.account / h.opening).to_numpy()
            paces.setdefault((r.lender, int(r.first_months)), []).append(share[1:7].mean() / share[0])
    settles = {key: float(np.median(got)) for key, got in paces.items()}
    done = deals[deals.ended & deals.pool_left.notna()]
    left = {name: float(part.pool_left.median()) for column in ("lender", "credit_group") for name, part in done.groupby(column) if len(part) >= fewest}
    return RunOff(by, back, left, settles)


def carry_on(row, past: pd.DataFrame, forecast: dict, run: RunOff) -> pd.DataFrame:
    """The months ahead of a deal still running. Its net loss follows the forecast month by month, and its pool
    shrinks the way the lender's earlier ones did. The deal ends once its balance is down to where the lender
    usually buys the rest, so losses after that point are not the deal's and are not here."""
    if int(forecast["age"]) != int(past.age.iloc[-1]):
        raise ValueError(f"{row.deal}: the forecast starts at month {forecast['age']} and the record ends at month {past.age.iloc[-1]}")
    points = np.maximum.accumulate([forecast["net"], *(forecast[f"at_{m}"] for m in FORECAST_ENDS[1:])])
    regular, payoffs, interest = (run.of(row, w) for w in ("regular", "payoffs", "interest"))
    back, stop = run.one(run.back, row, 0.4), run.one(run.left, row, CALL) * past.opening.iloc[0]
    age, period, left, month = int(past.age.iloc[-1]), int(past.period.iloc[-1]), float(past.closing.iloc[-1]), int(past.month.iloc[-1])
    lost = np.interp(np.arange(MONTHS + 1), FORECAST_ENDS, points)
    share = (past.account / past.opening).to_numpy()              # and a supplement account keeps the deal's own pace
    helped = 0.0 if share[-1] <= 0 else share[1:][-LATELY:].mean() if len(share) > 1 else share[0] * run.settles.get((row.lender, int(row.first_months)), 1.0)
    out = []
    for ahead in range(1, MONTHS - age + 1):
        gross = min(row.pool * (lost[ahead] - lost[ahead - 1]) / (1 - back), left * 0.5)
        line = {"month": month + ahead, "age": age + ahead, "period": period + ahead, "opening": left, "regular": left * regular[age + ahead], "payoffs": left * payoffs[age + ahead],
                "charged_off": gross, "recovered": gross * back, "interest": left * interest[age + ahead], "account": left * helped, "outside": left * helped, "source": "Forecast"}
        left = max(0.0, left - line["regular"] - line["payoffs"] - gross)
        out.append(line | {"closing": left})
        if left <= stop:
            break
    return finish(pd.DataFrame(out)) if out else past.iloc[:0]


def base_case(row, past: pd.DataFrame, forecast: dict | None, run: RunOff) -> pd.DataFrame:
    if row.ended or forecast is None:
        return past
    ahead = carry_on(row, past, forecast, run)
    return pd.concat([past, ahead], ignore_index=True)


# ---------------------------------------------------------------------------------------- a scenario
@dataclass
class Rates:
    """Monthly rates on the opening balance, one for each of the workbook's rows, and the deal's fixed facts."""
    regular: np.ndarray
    payoffs: np.ndarray
    charged_off: np.ndarray
    other: np.ndarray
    interest: np.ndarray
    outside: np.ndarray                            # cash from outside the loans
    recovered: np.ndarray                          # recoveries over the month's charge-offs, or over the balance when there are none
    start: float
    pool: float
    fee: np.ndarray                                # share of the opening balance
    on_record: int
    stop: float                                    # dollars left when the lender buys the rest
    reserve: float = 0.0


def rates(base: pd.DataFrame, pool: float, fee: float, first_months: int, reserve: float = 0.0) -> Rates:
    n = len(base)
    opening = base.opening.to_numpy()
    safe = np.where(opening > 0, opening, 1.0)
    got = {}
    for c in FLOWS:
        r = base[c].to_numpy() / safe
        got[c] = np.r_[r, np.full(MONTHS - n, r[-LATELY:].mean())]
    months = np.ones(MONTHS)
    months[0] = first_months
    return Rates(**got, start=float(opening[0]), pool=float(pool), fee=fee / 12 * months, on_record=n, stop=float(base.closing.iloc[-1]), reserve=float(reserve))


def due(original: list[float], coupon: list[float], paid: float) -> float:
    """A month's interest on what every class is still owed once `paid` has gone to principal from the top."""
    total = 0.0
    for size, rate in zip(original, coupon):
        gone = min(size, paid)
        paid -= gone
        total += (size - gone) * rate
    return total / 12


def cushion(base: pd.DataFrame, owed: dict[int, float]) -> np.ndarray | None:
    """How far below the loans the trust's own reports keep the bonds, month by month, as a share of the loans. A
    month whose report can't be read lies between its neighbors, and the months ahead keep the last one's share."""
    told = base[base.source == "Reported"]
    still = told.month.map(owed).astype(float)
    share = (1 - still / told.closing).where((still > 0) & (told.closing > 0))
    if share.isna().all():
        return None
    known = share.interpolate(limit_direction="both").to_numpy()
    return np.r_[known, np.full(MONTHS - len(known), known[-1])]


def to_principal(spare: float, so_far: float, total: float, closing: float, keep: float | None) -> float:
    """What a month's cash after interest pays off. `keep` is the share the bonds stay below the loans: once they are
    there, the rest goes to the lender."""
    if keep is None or closing <= 0 or so_far >= total:
        return spare
    return min(spare, max(0.0, total - so_far - closing * (1 - keep)))


def cash(r: Rates, s: Scenario, classes: pd.DataFrame | None = None, keep: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """The pool month by month under a scenario. With the bond classes, the lender buys the last loans only in a
    month when that pays every class in full. In the last month there is, whatever is left is bought."""
    names = ("opening", "regular", "payoffs", "charged_off", "other", "called", "closing", "interest", "outside", "recovered", "fee", "cash", "net_loss", "reserve")
    out = {k: np.zeros(MONTHS) for k in names}
    original, coupon = ([], []) if classes is None else (classes.original.tolist(), classes.rate.tolist())
    total, left, so_far = sum(original), r.start, 0.0
    for t in range(MONTHS):
        regular = left * r.regular[t]
        payoffs = min(left - regular, left * r.payoffs[t] * s.payoffs)
        full = left * r.charged_off[t] * s.losses
        lost = min(left - regular - payoffs, full)
        rest = max(0.0, left - regular - payoffs - lost - left * r.other[t])
        other = left - regular - payoffs - lost - rest
        back = left * r.recovered[t] * s.losses * (1 - s.haircut) * (lost / full if full > 0 else 1.0)
        interest, helped, fee = left * r.interest[t], left * r.outside[t], left * r.fee[t]
        came = regular + payoffs + interest + helped + back - fee
        owed = due(original, coupon, so_far)
        done = t == MONTHS - 1 or t + 1 >= r.on_record and rest <= r.stop + 0.5 and so_far + max(came + rest + r.reserve, 0.0) - owed >= total - 0.5
        called = rest if done else 0.0
        last = r.reserve if left > 0 and rest - called <= 0 else 0.0                    # the pool has run out
        for k, v in zip(names, (left, regular, payoffs, lost, other, called, rest - called, interest, helped, back, fee, came + called, lost - back, last)):
            out[k][t] = v
        money = max(came + called + last, 0.0)
        so_far += to_principal(money - min(money, owed), so_far, total, rest - called, None if keep is None else keep[t])
        left = rest - called
    return out


def pay(got: dict[str, np.ndarray], classes: pd.DataFrame, keep: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """The bonds month by month: `paid` is all cash that has gone to principal, and carries on past the last class.
    Interest comes out of the month's cash and never out of what was paid before, so once the pool is gone the
    classes still owed simply stay owed."""
    original, coupon = classes.original.to_numpy(float), classes.rate.to_numpy(float)
    through = np.cumsum(original)
    owed = np.zeros((MONTHS, len(original)))
    interest, paid = np.zeros(MONTHS), np.zeros(MONTHS)
    so_far = 0.0
    money = np.maximum(got["cash"] + got["reserve"], 0.0)
    for t in range(MONTHS):
        interest[t] = min(money[t], due(original.tolist(), coupon.tolist(), so_far))
        so_far += money[t] - interest[t] if keep is None else to_principal(money[t] - interest[t], so_far, through[-1], got["closing"][t], keep[t])
        paid[t] = so_far
        owed[t] = np.minimum(original, np.maximum(0.0, through - so_far))
    total = through[-1]
    left_over = np.maximum(0.0, paid - total)
    return {"interest": interest, "paid": paid, "owed": owed, "left_over": np.diff(np.r_[0.0, left_over]), "through": through}


# ---------------------------------------------------------------------------------------- break-even
def ends(r: Rates, losses, s: Scenario, classes: pd.DataFrame, keep: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The net loss (share of the pool) and the cash that reached principal by the end, for many loss multiples at
    once. The same steps as `cash` and `pay`, and a test holds the two together."""
    losses = np.asarray(losses, float)
    size, coupon = classes.original.to_numpy(float), classes.rate.to_numpy(float) / 12
    through, total = np.cumsum(size), float(size.sum())
    left, paid, net = np.full(len(losses), r.start), np.zeros(len(losses)), np.zeros(len(losses))
    for t in range(MONTHS):
        regular = left * r.regular[t]
        payoffs = np.minimum(left - regular, left * r.payoffs[t] * s.payoffs)
        full = left * r.charged_off[t] * losses
        lost = np.minimum(left - regular - payoffs, full)
        rest = np.maximum(0.0, left - regular - payoffs - lost - left * r.other[t])
        back = left * r.recovered[t] * losses * (1 - s.haircut) * np.divide(lost, full, out=np.ones(len(losses)), where=full > 0)
        came = regular + payoffs + left * (r.interest[t] + r.outside[t] - r.fee[t]) + back
        owed = (np.clip(through - paid[:, None], 0.0, size) * coupon).sum(axis=1)
        buys = np.full(len(losses), t == MONTHS - 1)
        if t + 1 >= r.on_record:
            buys |= (rest <= r.stop + 0.5) & (paid + np.maximum(came + rest + r.reserve, 0.0) - owed >= total - 0.5)
        closing = np.where(buys, 0.0, rest)
        money = np.maximum(came + rest - closing + np.where((left > 0) & (closing <= 0), r.reserve, 0.0), 0.0)
        spare = money - np.minimum(money, owed)
        if keep is not None:
            spare = np.where((closing > 0) & (paid < total), np.minimum(spare, np.maximum(0.0, total - paid - closing * (1 - keep[t]))), spare)
        paid, net, left = paid + spare, net + lost - back, closing
    return net / r.pool, paid


def break_even(r: Rates, classes: pd.DataFrame, s: Scenario, levels=LEVELS, keep: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """For each class, the net loss (share of the pool) at which it stops being paid in full, read between the
    two loss levels on either side of it. nan when it is still paid at the highest level, or not even at zero.

    Where the last loans no longer pay off every bond, the lender stops buying them. The pool then runs on, so the
    bonds get less at once and the loss is larger at once, and a line across that step means nothing. It is where
    the lowest class stops being paid. So more levels are tried between its two, and a class that falls there gets
    the largest loss among them that still pays it."""
    per = ends(r, [1.0], Scenario("Base"), classes)[0][0]
    tried = lambda at: ends(r, np.array(at) / per if per > 0 else np.zeros(len(at)), s, classes, keep)
    needs = np.cumsum(classes.original.to_numpy(float))
    first_short = lambda paid, need: int(np.argmax(paid < need - 0.5)) if (paid < need - 0.5).any() else len(paid)
    loss, paid = tried(levels)
    lowest = first_short(paid, needs[-1])
    if 0 < lowest < len(levels):
        low, high = levels[lowest - 1], levels[lowest]
        finer, reached = tried([low + (high - low) * j / (BETWEEN + 1) for j in range(1, BETWEEN + 1)])
    out = []
    for need in needs:
        k = first_short(paid, need)
        if k in (0, len(levels)):
            out.append(np.nan)
        elif k == lowest:
            n = first_short(reached, need)
            out.append(finer[n - 1] if n else loss[k - 1])
        else:
            out.append(loss[k - 1] + (paid[k - 1] - need) / (paid[k - 1] - paid[k]) * (loss[k] - loss[k - 1]))
    return np.array(out), np.stack([loss, paid])


def break_even_exactly(r: Rates, need_class: int, classes: pd.DataFrame, s: Scenario, keep: np.ndarray | None = None) -> float:
    """The same by closing in on it, to see what reading between levels costs. nan as above."""
    per = ends(r, [1.0], Scenario("Base"), classes)[0][0]
    need = float(np.cumsum(classes.original.to_numpy(float))[need_class])
    low, high = 0.0, LEVELS[-1] / per if per > 0 else 0.0
    found = np.nan
    for _ in range(6):
        tries = np.linspace(low, high, 31)
        loss, paid = ends(r, tries, s, classes, keep)
        short = paid < need - 0.5
        if short[0] or not short.any():
            return np.nan
        k = int(np.argmax(short))
        low, high, found = tries[k - 1], tries[k], float(loss[k - 1])
    return found
