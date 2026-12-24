"""What each lender's money columns mean, and how each loan ended.

The loan files are stored as filed (loans.py). Lenders fill the same columns in different ways, so this
step makes them alike, counts each charge-off once, and dates how every loan ended. It writes `loans` (one
row per loan), `loan_months` (one row per loan and month) and `pool_months` (the deal's totals by month).
Each rule comes from comparing the files with the lender's own monthly reports (docs/data_notes.md).
"""
from __future__ import annotations

import json

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from . import absee
from . import loans as L
from .loans import FLOWS, History

LOANS, MONTHS, POOL = config.LAKE / "loans", config.LAKE / "loan_months", config.LAKE / "pool_months"
RULES = 1                                          # raised when a rule changes, so stored deals are worked out again
POOL_SUMS = ("chargeoff", "recovery", "end_balance", "interest", "principal", "repo_proceeds", "repurchase", "adjustment", "other")
LEAST_CHARGEOFF = 10_000                           # $100: a smaller write-off is a leftover at payoff, not a default

# What a lender's adjustment column holds, settled by comparing it with the lender's own monthly reports.
ADJUSTMENT_IS_PRINCIPAL = ("world-omni", "world-omni-select", "hyundai", "mercedes-benz", "capital-one")
ADJUSTMENT_IS_LOSS = ("volkswagen",)

# How a loan ended.
OPEN, CHARGED_OFF, PAID_OFF, REMOVED, UNEXPLAINED = 0, 1, 2, 3, 4
ENDINGS = {OPEN: "open at the last report", CHARGED_OFF: "charged off", PAID_OFF: "paid off",
           REMOVED: "repurchased, sold or moved", UNEXPLAINED: "left the file with no explanation"}


def carried(h: History, opening: np.ndarray) -> np.ndarray:
    """The balance each loan brings into each month: what it closed its last reported month with."""
    end, here = h.values["end_balance"], h.present
    out = np.empty_like(end)
    balance = opening.astype(np.int32)
    for t in range(end.shape[1]):
        out[:, t] = balance
        balance = np.where(here[:, t], end[:, t], balance)
    return out


def alike(h: History, opening: np.ndarray, lender: str = "") -> dict:
    """Make the money columns mean the same thing for every lender, in place. Each rule comes from
    comparing the files with the lender's own monthly reports (docs/data_notes.md).

    1. Capital One files recoveries as negative numbers.
    2. Ally and Fifth Third file charge-offs net: a later recovery is also a negative charge-off, and at
       Ally the sale of the car has already come off the first amount. The loss before recoveries is the
       balance that was written off, and what came back is the difference.
    3. AmeriCredit, GM Financial, Santander and others file the cost of taking a car back as negative
       sale proceeds. It comes off recoveries, unless the recovery column already shows it.
    4. The adjustment column holds payments that were reversed or refunded. They come off principal.
    """
    v = h.values
    rec, off, prin, adj, sale = (v[k] for k in ("recovery", "chargeoff", "principal", "adjustment", "repo_proceeds"))
    notes: dict = {}
    if rec.sum(dtype=np.int64) < 0:
        np.negative(rec, out=rec)
        notes["recoveries_filed_negative"] = True
    before, end, here = carried(h, opening), v["end_balance"], h.present
    left = np.where(here, before.astype(np.int64) - end, 0)                 # the balance that left this month
    has = rec != 0
    if has.sum() >= 20 and (has & (off == -rec)).sum() > 0.5 * has.sum():
        twice = (off < 0) & (prin >= -off) & (np.abs(left - prin - off) <= 100)
        prin[twice] += off[twice]
        gone = np.maximum(left - prin, 0)                                   # written off, before anything came back
        event = here & ((off != 0) | ((v["zero_code"] & absee.BIT[4]) > 0) & (gone > 0) & (end <= 0))
        gross = np.where(event & (off >= 0), gone, 0)
        rec[...] = np.where(event, gross - off, 0)
        off[...] = gross
        notes["chargeoffs_filed_net"] = True
    else:
        cost = (sale < 0) & (rec != sale)
        rec[cost] += sale[cost]
        notes["costs_off_recoveries_cents"] = int(sale[cost].sum(dtype=np.int64))
    if lender in ADJUSTMENT_IS_PRINCIPAL:
        wrong = here & (adj != 0)
    else:
        wrong = here & (adj < 0) & (np.abs(left - prin - off - adj) <= 100)
    notes["payments_taken_back_cents"] = int(adj[wrong].sum(dtype=np.int64))
    prin[wrong] += adj[wrong]
    adj[wrong] = 0
    return notes


def endings(h: History, opening: np.ndarray, due: np.ndarray) -> dict[str, np.ndarray]:
    # `due` is the next payment shown in each loan's last record.
    """How and when each loan ended (docs/plan.md, section 5).

    A charge-off is $100 or more written off, or the code for one on a loan that still owed something.
    Smaller amounts are leftovers written off as a loan pays off.
    """
    v, p = h.values, h.present
    n, t = p.shape
    first = lambda mask: np.where(mask.any(axis=1), mask.argmax(axis=1), t)              # t means never
    code = lambda k: (v["zero_code"] & absee.BIT[k]) > 0
    written = np.cumsum(np.maximum(v["chargeoff"], 0), axis=1, dtype=np.int64)
    owed = carried(h, opening) >= LEAST_CHARGEOFF
    off = first(p & ((written >= LEAST_CHARGEOFF) & (v["chargeoff"] > 0) | code(4) & owed))
    removed = first(p & (code(2) | code(3) | code(5)))
    zero = first(p & ((v["end_balance"] <= 0) | code(1)))
    last = t - 1 - p[:, ::-1].argmax(axis=1)
    seen = p.any(axis=1)
    how, when = np.full(n, OPEN, np.int8), np.full(n, t, np.int32)
    rows = np.arange(n)

    is_off = off < t
    how[is_off], when[is_off] = CHARGED_OFF, off[is_off]
    is_removed = ~is_off & (removed < t)
    how[is_removed], when[is_removed] = REMOVED, removed[is_removed]
    is_paid = ~is_off & ~is_removed & (zero < t)
    how[is_paid], when[is_paid] = PAID_OFF, zero[is_paid]

    left = ~is_off & ~is_removed & ~is_paid & (last < t - 1) & seen                       # the file goes on without it
    balance, late = v["end_balance"][rows, last], v["days_late"][rows, last]
    could_clear = left & (late < 60) & (due >= balance)
    how[could_clear], when[could_clear] = PAID_OFF, np.minimum(last + 1, t - 1)[could_clear]
    lost = left & ~could_clear
    how[lost], when[lost] = UNEXPLAINED, last[lost]
    never = ~seen                                                                          # gone before month 1 ended
    how[never], when[never] = np.where(opening[never] > 0, UNEXPLAINED, PAID_OFF), 0
    still = how == OPEN
    when[still] = t - 1
    return {"ending": how, "end_month": when + 1, "last_month": np.where(seen, last + 1, 0).astype(np.int32)}


def settle(h: History, opening: np.ndarray) -> dict:
    """Count every charge-off once, in place.

    Some files repeat a charged-off amount in the months after it, on a loan that no longer has a
    balance. And some loans come back: the lender takes the charge-off back and the loan has a balance
    again. Most lenders file that as a negative amount. Where they do not, the earlier amount is taken
    back here in the month the loan returns, which is what the lender's own monthly report does. A
    loan's charge-offs never add up to less than zero.
    """
    v = h.values
    rows = np.flatnonzero((v["chargeoff"] != 0).any(axis=1))
    notes = {"repeated_chargeoffs": 0, "repeated_chargeoff_cents": 0, "returned_loans": 0, "returned_cents": 0}
    if len(rows):
        amount, end, here = v["chargeoff"][rows].astype(np.int64), v["end_balance"][rows], h.present[rows]
        so_far, balance = np.zeros(len(rows), np.int64), opening[rows].astype(np.int64)
        for t in range(amount.shape[1]):
            x = amount[:, t]
            gone = (so_far > 0) & (balance <= 0)
            repeat = gone & (x > 0) & (end[:, t] <= 0)
            notes["repeated_chargeoffs"] += int(repeat.sum())
            notes["repeated_chargeoff_cents"] += int(x[repeat].sum())
            back = gone & here[:, t] & (end[:, t] > 0) & (x >= 0)
            notes["returned_loans"] += int(back.sum())
            notes["returned_cents"] += int(so_far[back].sum())
            x = np.where(repeat, 0, np.where(back, x - so_far, x))
            x = np.maximum(x, -so_far)
            so_far += x
            amount[:, t] = x
            balance = np.where(here[:, t], end[:, t], balance)
        v["chargeoff"][rows] = amount.astype(np.int32)
    sale = v["repo_proceeds"]                                   # the same sale shown again month after month
    again = (sale[:, 1:] != 0) & (sale[:, 1:] == sale[:, :-1])
    notes["repeated_sales"] = int(again.sum())
    sale[:, 1:][again] = 0
    return notes


def cash(h: History, opening: np.ndarray, end: dict[str, np.ndarray], lender: str = "") -> dict:
    """The rest of the money columns, once it is known how each loan ended. In place.

    A few files show a recovery on a charged-off loan a second time as principal. When a lender buys a
    loan back, the files show the balance leaving and not the price, which the deal's documents set at
    the balance: that amount goes in `repurchase` when the file leaves it blank. And Volkswagen's
    reports count what it adjusts away at a payoff as a loss.
    """
    v, n = h.values, len(opening)
    month = np.arange(h.present.shape[1])
    off = (end["ending"] == CHARGED_OFF)[:, None] & (month[None, :] >= end["end_month"][:, None] - 1)
    twice = off & (v["recovery"] != 0) & (v["principal"] == v["recovery"])
    notes = {"recoveries_shown_as_principal": int(twice.sum()), "recoveries_shown_as_principal_cents": int(v["principal"][twice].sum(dtype=np.int64))}
    v["principal"][twice] = 0
    rows = np.flatnonzero(end["ending"] == REMOVED)
    at = end["end_month"][rows] - 1
    before = np.where(at > 0, v["end_balance"][rows, np.maximum(at - 1, 0)], opening[rows]).astype(np.int64)
    price = before - v["principal"][rows, at] - v["chargeoff"][rows, at] - v["end_balance"][rows, at]
    blank = (v["repurchase"][rows, at] == 0) & (price > 0)
    v["repurchase"][rows[blank], at[blank]] = price[blank]
    notes.update(bought_back=int(blank.sum()), bought_back_cents=int(price[blank].sum()))
    if lender in ADJUSTMENT_IS_LOSS:
        lost = h.present & (v["adjustment"] > 0) & (v["end_balance"] <= 0)
        notes["adjusted_away_cents"] = int(v["adjustment"][lost].sum(dtype=np.int64))
        v["chargeoff"][lost] += v["adjustment"][lost]
        v["adjustment"][lost] = 0
    return notes


def _middle(values: pa.ChunkedArray | pa.Array) -> float:
    """The median of the numbers above zero, or 0 when there are none."""
    got = values.to_numpy(zero_copy_only=False).astype(float)
    got = got[got > 0]                                          # drops the missing ones as well
    return float(np.median(got)) if len(got) else 0.0


def same_units(loans: dict, notes: dict) -> None:
    """Rates and payment-to-income as a share of one, and the servicing fee as a yearly rate, whichever
    way the lender filed them. Every deal is checked by itself. All three are stored in millionths."""
    def scale(name: str, by: float) -> None:
        got = loans[name].to_numpy(zero_copy_only=False).astype(float)
        loans[name] = pa.array(np.where(np.isnan(got), 0, np.round(got * by)).astype(np.int64), pa.int64(), mask=np.isnan(got))

    rate = _middle(loans["rate"]) / 1e6
    if rate > 0.6:                                              # 2.99 for 2.99%
        scale("rate", 0.01)
        notes["rate_filed_as_percent"] = True
        rate /= 100
    if rate and not config.RATE_MEDIAN_RANGE[0] <= rate <= config.RATE_MEDIAN_RANGE[1]:
        raise RuntimeError(f"the middle interest rate is {rate:.4f}, which cannot be right")
    if _middle(loans["pti"]) / 1e6 > 0.8:                       # 6.15 for 6.15%
        scale("pti", 0.01)
        notes["pti_filed_as_percent"] = True
    fee = _middle(loans["servicing_fee"]) / 1e6
    if fee > 0.1:                                               # 1.0 for 1%
        scale("servicing_fee", 0.01)
        notes["fee_filed_as_percent"] = True
    elif 0 < fee < 0.002:                                       # 0.0008 a month for 1% a year
        got = loans["servicing_fee"].to_numpy(zero_copy_only=False).astype(float)
        loans["servicing_fee"] = pa.array((np.round(got * 12 / 1000) * 1000).astype(np.int64))
        notes["fee_filed_as_monthly"] = True
    notes["servicing_fee"] = _middle(loans["servicing_fee"]) / 1e6
    notes["middle_rate"] = rate


def work_out(h: History, facts: dict | pa.Table, notes: dict) -> tuple[pa.Table, pa.Table, pa.Table, dict]:
    """The three tables of one deal, from its files as filed. Changes `h`."""
    facts = facts if isinstance(facts, pa.Table) else pa.table(facts)
    lender = notes["deal"].rsplit("-20", 1)[0]
    opening = facts["opening_balance"].to_numpy().astype(np.int64)
    out = dict(notes, rules=RULES)
    out.update(alike(h, opening, lender))
    end = endings(h, opening, facts["last_due"].to_numpy())    # dated by the file's own first charge-off
    out.update(settle(h, opening))
    out.update(cash(h, opening, end, lender))
    n = len(opening)
    rows, last = np.arange(n), np.maximum(end["last_month"] - 1, 0)
    loans = {"loan": pa.array(np.arange(n, dtype=np.int32)), **{k: facts[k] for k in facts.column_names if k not in ("last_seen", "last_due")},
             **{k: pa.array(x.astype(np.int16)) for k, x in end.items()}}
    loans.update({f"total_{k}": pa.array(h.values[k].sum(axis=1, dtype=np.int64)) for k in FLOWS})
    loans["last_balance"] = pa.array(h.values["end_balance"][rows, last].astype(np.int64))
    loans["last_days_late"] = pa.array(h.values["days_late"][rows, last].astype(np.int64))
    for name, day in (("late_60", 60), ("late_30", 30)):
        hit = h.present & (h.values["days_late"] >= day) & (h.values["end_balance"] > 0)
        loans[f"first_{name}"] = pa.array(np.where(hit.any(1), hit.argmax(1) + 1, 0).astype(np.int16))
    same_units(loans, out)
    month = np.arange(1, h.present.shape[1] + 1)
    # A loan stays while it has a balance, or money still moves.
    months = L.month_table(h, h.present & ((h.values["end_balance"] > 0) | L.moving(h) | (month[None, :] == end["end_month"][:, None])))
    pool = []
    for m in notes["months_filed"]:
        at = m - 1
        pool.append({"deal": notes["deal"], "month": m, "period": notes["first_period"] + at, "open_loans": int((h.present[:, at] & (h.values["end_balance"][:, at] > 0)).sum()),
                     **{k: int(h.values[k][:, at].sum(dtype=np.int64)) for k in POOL_SUMS},
                     "written_off": int(np.maximum(h.values["chargeoff"][:, at], 0).sum(dtype=np.int64))})      # before any were taken back
    return pa.table(loans), months, pa.Table.from_pylist(pool), out


def tidy_deal(deal: str) -> dict:
    """Work out one stored deal and write its tables. The totals are written last."""
    loans, months, pool, notes = work_out(*L.open_raw(deal))
    L.write(MONTHS, deal, months, months=True)
    L.write(LOANS, deal, loans)
    L.write(POOL, deal, pool.replace_schema_metadata({"notes": json.dumps(notes)}), level=3)
    return notes


def notes_of(deal: str) -> dict:
    return json.loads(pq.read_schema(POOL / f"{deal}.parquet").metadata[b"notes"])


def up_to_date(deal: str) -> bool:
    """Whether a deal was worked out with these rules from the files now stored."""
    path = POOL / f"{deal}.parquet"
    return path.exists() and notes_of(deal).get("rules", 0) == RULES and path.stat().st_mtime >= (L.FILES / f"{deal}.parquet").stat().st_mtime
