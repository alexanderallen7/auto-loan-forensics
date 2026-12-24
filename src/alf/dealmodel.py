"""The deal model behind the Excel workbook, written in Python so that one can check the other.

The base case is what the deal's reports and loan files show, month by month, and for a deal still running
the forecast of docs/plan.md, section 9, for the months ahead. A scenario changes three things: how large the
losses are, how much of the recoveries comes in, and how fast loans are paid off early. Every other monthly
rate stays as it was, as a share of the balance the month began with.

The bonds are paid in the simplest order there is: the servicing fee, then interest on every class, then
principal from the top class down, with nothing going to the lender until every class is paid. The cash in
the reserve account is added in the month the pool runs out. Real deals differ. They let the lender take
cash out once the cushion reaches a target, draw on the reserve account in any month that falls short, and
change the order when losses get high. None of that is here, and the workbook says so.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, cubes
from .ingest import deal_months as D
from .ingest import rules as R

MONTHS = 96                                        # rows in the workbook's monthly sheets
LATELY = 6                                         # past the last month on record, rates are the average of its last six
CALL = 0.10                                        # share of the pool left when a lender with no ended deals buys the rest
FORECAST_ENDS = (0, *cubes.STRETCHES)
FLOWS = ("regular", "payoffs", "charged_off", "other", "interest", "recovered")
# The loss levels behind the break-evens: the net loss each one would give, as a share of the pool, if a pool
# that loses more did not also shrink faster. The highest ones lose nearly everything in the first months.
LEVELS = (0, 0.005, 0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10, 0.125, 0.15, 0.175, 0.20, 0.225, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60, 0.80, 1.0, 1.3, 1.7, 2.5, 4.0)


@dataclass(frozen=True)
class Scenario:
    name: str
    losses: float = 1.0                            # times the base case's charge-offs
    haircut: float = 0.0                           # share of the recoveries that does not come in
    payoffs: float = 1.0                           # times the base case's early payoffs


SCENARIOS = (Scenario("Base"), Scenario("Downside", 1.5, 0.10, 0.90), Scenario("Severe", 2.5, 0.25, 0.75))


# ------------------------------------------------------------------------------------ the base case
def history(row) -> pd.DataFrame:
    """One line for each month on record. Charge-offs are the ones the deal's reports give, and what came back
    is those less the change in the reports' running total of net losses, so the months add up to the number
    shown everywhere else. The loan files give the rest. In Santander's deals what came back includes what the
    lender paid for loans it had already charged off.

    The record ends with the last report. GM Financial's loan files come out a week before its reports, so its
    newest file can be a month ahead, and that month waits. A last month with a report and no loan file has no
    payments on record: it opens where the month before closed and gets interest at that month's rate."""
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
    out["source"] = "Reported"
    return finish(out)


def finish(t: pd.DataFrame) -> pd.DataFrame:
    """Cents, and whatever else moved the balance as its own column, so that every line adds up."""
    for c in ("opening", "closing", *FLOWS):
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
    done = deals[deals.ended & deals.pool_left.notna()]
    left = {name: float(part.pool_left.median()) for column in ("lender", "credit_group") for name, part in done.groupby(column) if len(part) >= fewest}
    return RunOff(by, back, left)


def carry_on(row, past: pd.DataFrame, forecast: dict, run: RunOff) -> pd.DataFrame:
    """The months ahead of a deal still running. Its net loss follows the forecast month by month, and its pool
    shrinks the way the lender's earlier ones did. The deal ends once its balance is down to where the lender
    usually buys the rest, so losses after that point are not the deal's and are not here."""
    points = np.maximum.accumulate([forecast["net"], *(forecast[f"at_{m}"] for m in FORECAST_ENDS[1:])])
    waiting = max(0, int(row.age) - int(past.age.iloc[-1]))  # the forecast starts at the newest loan file, which can be a month ahead of the reports
    when, points = [m + waiting for m in FORECAST_ENDS], points.tolist()
    if waiting:                                              # what that month lost comes first
        when, points = [0, *when], [min(points[0], float((past.charged_off - past.recovered).sum()) / row.pool), *points]
    regular, payoffs, interest = (run.of(row, w) for w in ("regular", "payoffs", "interest"))
    back, stop = run.one(run.back, row, 0.4), run.one(run.left, row, CALL) * past.opening.iloc[0]
    age, period, left, month = int(past.age.iloc[-1]), int(past.period.iloc[-1]), float(past.closing.iloc[-1]), int(past.month.iloc[-1])
    lost = np.interp(np.arange(MONTHS + 1), when, points)
    out = []
    for ahead in range(1, MONTHS - age + 1):
        gross = min(row.pool * (lost[ahead] - lost[ahead - 1]) / (1 - back), left * 0.5)
        line = {"month": month + ahead, "age": age + ahead, "period": period + ahead, "opening": left, "regular": left * regular[age + ahead], "payoffs": left * payoffs[age + ahead],
                "charged_off": gross, "recovered": gross * back, "interest": left * interest[age + ahead], "source": "Forecast"}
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
    for c in ("regular", "payoffs", "charged_off", "other", "interest", "recovered"):
        r = base[c].to_numpy() / safe
        got[c] = np.r_[r, np.full(MONTHS - n, r[-LATELY:].mean())]
    months = np.ones(MONTHS)
    months[0] = first_months
    return Rates(**got, start=float(opening[0]), pool=float(pool), fee=fee / 12 * months, on_record=n, stop=float(base.closing.iloc[-1]), reserve=float(reserve))


def cash(r: Rates, s: Scenario) -> dict[str, np.ndarray]:
    """The pool month by month under a scenario."""
    names = ("opening", "regular", "payoffs", "charged_off", "other", "called", "closing", "interest", "recovered", "fee", "cash", "net_loss", "reserve")
    out = {k: np.zeros(MONTHS) for k in names}
    left = r.start
    for t in range(MONTHS):
        regular = left * r.regular[t]
        payoffs = min(left - regular, left * r.payoffs[t] * s.payoffs)
        full = left * r.charged_off[t] * s.losses
        lost = min(left - regular - payoffs, full)
        rest = max(0.0, left - regular - payoffs - lost - left * r.other[t])
        other = left - regular - payoffs - lost - rest
        done = t + 1 >= r.on_record and rest <= r.stop + 0.5 or t == MONTHS - 1
        called = rest if done else 0.0
        back = left * r.recovered[t] * s.losses * (1 - s.haircut) * (lost / full if full > 0 else 1.0)
        interest, fee = left * r.interest[t], left * r.fee[t]
        last = r.reserve if left > 0 and rest - called <= 0 else 0.0                    # the pool has run out
        for k, v in zip(names, (left, regular, payoffs, lost, other, called, rest - called, interest, back, fee, regular + payoffs + called + interest + back - fee, lost - back, last)):
            out[k][t] = v
        left = rest - called
    return out


def pay(got: dict[str, np.ndarray], classes: pd.DataFrame) -> dict[str, np.ndarray]:
    """The bonds month by month: `paid` is all cash that has gone to principal, and carries on past the last class.
    Interest comes out of the month's cash and never out of what was paid before, so once the pool is gone the
    classes still owed simply stay owed."""
    original, coupon = classes.original.to_numpy(float), classes.rate.to_numpy(float)
    through = np.cumsum(original)
    owed = np.zeros((MONTHS, len(original)))
    interest, paid = np.zeros(MONTHS), np.zeros(MONTHS)
    before, so_far = original, 0.0
    money = np.maximum(got["cash"] + got["reserve"], 0.0)
    for t in range(MONTHS):
        interest[t] = min(money[t], float(coupon @ before) / 12)
        so_far += money[t] - interest[t]
        paid[t] = so_far
        before = np.minimum(original, np.maximum(0.0, through - so_far))
        owed[t] = before
    total = through[-1]
    left_over = np.maximum(0.0, paid - total)
    return {"interest": interest, "paid": paid, "owed": owed, "left_over": np.diff(np.r_[0.0, left_over]), "through": through}


# ---------------------------------------------------------------------------------------- break-even
def break_even(r: Rates, classes: pd.DataFrame, s: Scenario, levels=LEVELS) -> tuple[np.ndarray, np.ndarray]:
    """For each class, the net loss (share of the pool) at which it stops being paid in full, read between the
    two loss levels on either side of it. nan when it is still paid at the highest level, or not even at zero."""
    base = cash(r, Scenario("Base"))
    per = base["net_loss"].sum() / r.pool
    loss, paid = [], []
    for level in levels:
        got = cash(r, Scenario("", level / per if per > 0 else 0.0, s.haircut, s.payoffs))
        loss.append(got["net_loss"].sum() / r.pool)
        paid.append(pay(got, classes)["paid"][-1])
    loss, paid = np.array(loss), np.array(paid)
    out = []
    for need in np.cumsum(classes.original.to_numpy(float)):
        short = np.flatnonzero(paid < need)
        if not len(short) or short[0] == 0:
            out.append(np.nan)
            continue
        k = short[0]
        out.append(loss[k - 1] + (paid[k - 1] - need) / (paid[k - 1] - paid[k]) * (loss[k] - loss[k - 1]))
    return np.array(out), np.stack([loss, paid])


def break_even_exactly(r: Rates, need_class: int, classes: pd.DataFrame, s: Scenario) -> float:
    """The same by halving the interval fifty times, to see how much reading between levels costs."""
    per = cash(r, Scenario("Base"))["net_loss"].sum() / r.pool
    need = float(np.cumsum(classes.original.to_numpy(float))[need_class])
    low, high = 0.0, LEVELS[-1] / per
    for _ in range(50):
        middle = (low + high) / 2
        got = cash(r, Scenario("", middle, s.haircut, s.payoffs))
        low, high = (middle, high) if pay(got, classes)["paid"][-1] >= need else (low, middle)
    return float(cash(r, Scenario("", low, s.haircut, s.payoffs))["net_loss"].sum() / r.pool)
