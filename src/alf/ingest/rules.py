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
RULES = 12                                         # raised when a rule changes, so stored deals are worked out again
POOL_SUMS = ("chargeoff", "recovery", "end_balance", "interest", "principal", "repo_proceeds", "repurchase", "adjustment", "other")
LEAST_CHARGEOFF = 10_000                           # $100: a smaller write-off is a leftover at payoff, not a default

# What a lender's adjustment column holds, settled by comparing it with the lender's own monthly reports.
ADJUSTMENT_IS_PRINCIPAL = ("world-omni", "world-omni-select", "hyundai", "mercedes-benz", "capital-one")
ADJUSTMENT_IS_LOSS = ("volkswagen",)
ADJUSTMENT_REPEATS = ("bmw",)                      # the part of the principal that was paid early, shown a second time
ADJUSTMENT_HOLDS_PRINCIPAL = ("carmax",)           # until September 2021 part of a payment sits there, mostly at payoff
CANCELLED_WAS_NOT_PAID = ("carvana",)              # principal on a written-off loan with an adjustment that takes it away
PRINCIPAL_IS_THE_DROP = ("bmw",)                   # files principal a few dollars off, and 0.4% of the pool too much in month 1
PAID_BEFORE_CUTOFF = 0.001                         # the share of a pool that has to be missing in month 1 before it means that
# Lenders whose recovery column leaves out what repossessed cars sold for, which has a column of its own.
PROCEEDS_APART = ("americredit", "gm-financial")
# Carvana's files up to December 2021 count each sale twice in the recovery column.
SALE_COUNTED_TWICE = {"carvana": 2022 * 12}
# These files show principal paid and no interest on about one loan in twenty, from December 2023 to September 2025.
INTEREST_LEFT_OUT = {"carmax": (2023 * 12 + 11, 2025 * 12 + 8), "carmax-select": (2023 * 12 + 11, 2025 * 12 + 8)}
LEAST_PAYMENT = 1_000                              # $10 of principal: anything less is not a payment
SERIOUSLY_LATE = 60                                # days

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


def public(notes: dict) -> bool:
    """Whether the launch file was filed by the sale and shows the pool the deal opened with."""
    launch, opened = notes["launch_file"], notes["first_file"]["opened"]
    return bool(launch and opened) and launch["filed"] <= notes["sale"] and min(abs(launch["closed"] / opened - 1), abs(launch["opened"] / opened - 1)) < 0.001


def brought_in(h: History, opening: np.ndarray) -> int:
    """Some first files open every loan at zero and bring its balance in as a negative adjustment. That
    is the balance the deal bought. In place. Returns how many loans it was."""
    a = h.values["adjustment"]
    at = np.flatnonzero((opening == 0) & h.present[:, 0] & (a[:, 0] < 0))
    opening[at] = -a[at, 0].astype(np.int64)
    a[at, 0] = 0
    return len(at)


def alike(h: History, opening: np.ndarray, lender: str = "", first_period: int = 0) -> dict:
    """Make the money columns mean the same thing for every lender, in place.

    1. Capital One files recoveries as negative numbers.
    2. Ally and Fifth Third file charge-offs net: a later recovery is also a negative charge-off, and at
       Ally the sale of the car has already come off the first amount. The loss before recoveries is the
       balance that was written off, and what came back is the difference.
    3. AmeriCredit and GM Financial keep sale proceeds apart from other recoveries, so the two columns are
       added up. Santander and others put the proceeds in both, and file the cost of taking a car back as
       negative proceeds only. That cost comes off recoveries, unless the recovery column shows it too.
       Carvana's files up to December 2021 hold each sale twice in the recovery column, so one comes off.
    4. The adjustment column holds payments that were reversed or refunded. They come off principal. On a
       loan already charged off the column means something else, and settle() deals with it. At CarMax it
       also holds part of what was paid, which its reports count as principal collected, so it is added. When
       Carvana sells a loan it has written off, the file shows the whole balance as principal and cancels it.
       Its reports count neither, so both are dropped.
    5. An adjustment the balance never followed changed nothing, so it is dropped. Drive 2020-1 files the
       whole balance of 198 loans that way in one month, and the loans carry on as before.
    6. California Republic shows a recovery a second time as principal.
    7. BMW's adjustment column repeats the part of the month's principal that was paid early, so it is dropped.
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
        twice = max(0, min(rec.shape[1], SALE_COUNTED_TWICE.get(lender, 0) - first_period))
        notes["sales_counted_twice_cents"] = int(sale[:, :twice].sum(dtype=np.int64))
        rec[:, :twice] -= sale[:, :twice]
        apart = sale != 0 if lender in PROCEEDS_APART else (sale < 0) & (rec != sale)
        apart[:, :twice] = False
        rec[apart] += sale[apart]
        notes["proceeds_added_to_recoveries_cents"] = int(sale[apart].sum(dtype=np.int64))
    written = np.zeros(here.shape, np.int64)
    written[:, 1:] = np.cumsum(np.maximum(off, 0), axis=1, dtype=np.int64)[:, :-1]
    finished = (written > 0) & (before <= 0)
    followed = np.abs(left - prin - off - adj) <= 100                       # the balance moved by the adjustment too
    held = here & (adj > 0) & followed & (lender in ADJUSTMENT_HOLDS_PRINCIPAL)
    notes["principal_in_adjustments_cents"] = int(adj[held].sum(dtype=np.int64))
    prin[held] += adj[held]
    adj[held] = 0
    never = np.where(here & finished & (adj < 0) & (prin > 0) & (lender in CANCELLED_WAS_NOT_PAID), np.minimum(prin, -adj), 0)
    notes["principal_cancelled_cents"] = int(never.sum(dtype=np.int64))
    prin -= never
    adj += never
    if lender in ADJUSTMENT_IS_PRINCIPAL:
        wrong = here & (adj != 0)
    else:
        wrong = here & ~finished & (adj < 0) & followed
    notes["payments_taken_back_cents"] = int(adj[wrong].sum(dtype=np.int64))
    prin[wrong] += adj[wrong]
    adj[wrong] = 0
    if lender in ADJUSTMENT_REPEATS:
        repeats = here & (adj > 0) & (adj <= prin)
        notes["adjustments_repeating_principal_cents"] = int(adj[repeats].sum(dtype=np.int64))
        adj[repeats] = 0
    if lender not in ADJUSTMENT_IS_LOSS:
        idle = here & ~finished & (adj != 0) & (np.abs(left - prin - off) <= 100)
        notes["idle_adjustments_cents"] = int(np.abs(adj[idle].astype(np.int64)).sum())
        adj[idle] = 0
    shown_twice = here & has & (prin == rec) & (finished | (off > 0)) & (np.abs(left - off) <= 100)
    notes["recoveries_shown_as_principal_cents"] = int(prin[shown_twice].sum(dtype=np.int64))
    prin[shown_twice] = 0
    return notes


def never_left(h: History, opening: np.ndarray) -> dict:
    """A loan marked as bought back, sold or moved that carries on with a balance never left. In place.

    Exeter 2021-1 marks 433 loans that way in its first month and shows them as usual from the second. The
    mark is taken off, the balance is put back, and whatever is missing from it counts as paid.
    """
    v, here = h.values, h.present
    gone = here & ((v["zero_code"] & (absee.BIT[2] | absee.BIT[3] | absee.BIT[5])) > 0)
    open_ = here & (v["end_balance"] > 0) & ~gone
    later = np.zeros_like(open_)                                            # open in some later month
    later[:, :-1] = np.logical_or.accumulate(open_[:, ::-1], axis=1)[:, ::-1][:, 1:]
    wrong = gone & later
    rows = np.flatnonzero(wrong.any(axis=1))
    notes = {"never_left": len(rows), "never_left_cents": 0}
    if not len(rows):
        return notes
    cols = {k: v[k][rows].astype(np.int64) for k in ("end_balance", "principal", "chargeoff", "adjustment", "repurchase", "zero_code")}
    end, bad, seen = cols["end_balance"], wrong[rows], here[rows]
    for k in ("adjustment", "repurchase"):
        cols[k][bad] = 0
    cols["zero_code"][bad] &= ~(absee.BIT[2] | absee.BIT[3] | absee.BIT[5])
    needed = np.zeros(len(rows), np.int64)                                  # what the next month opened with
    for t in range(end.shape[1] - 1, -1, -1):
        blank = bad[:, t] & (end[:, t] <= 0)
        end[blank, t] = needed[blank]
        opened = np.maximum(end[:, t], 0) + sum(cols[k][:, t] for k in ("principal", "chargeoff", "adjustment", "repurchase"))
        needed = np.where(seen[:, t], opened, needed)
    balance = opening[rows].astype(np.int64)
    for t in range(end.shape[1]):
        b = bad[:, t]
        notes["never_left_cents"] += int(balance[b].sum())
        missing = np.where(b, balance - end[:, t] - cols["principal"][:, t] - cols["chargeoff"][:, t], 0)
        cols["principal"][:, t] += np.maximum(missing, 0)
        cols["adjustment"][:, t] += np.minimum(missing, 0)
        balance = np.where(seen[:, t], end[:, t], balance)
    for k, got in cols.items():
        v[k][rows] = got.astype(v[k].dtype)
    return notes


def balances_agree(h: History, opening: np.ndarray, rate: np.ndarray, lender: str = "") -> dict:
    """What an open loan's balance fell by is what was paid on it. In place, `opening` too.

    1. Hyundai 2023-B and 2025-C show each loan from the first of a month and were cut off days into it. What
       left the balance in those days, with no payment shown, went to Hyundai, so the loans open that much lower.
       The pools then match the ones in the first reports.
    2. World Omni 2024-A and GM Financial 2026-1 filed their first month on a smaller pool. The balance of a loan
       it leaves out kept falling, which counts as principal, and interest at the loan's own rate goes with it.
    3. BMW's principal is a few dollars off what the balance fell by, and 0.4% of the pool too high in the first
       month. Its reports count what the balance fell by.
    """
    v, here = h.values, h.present
    before = carried(h, opening).astype(np.int64)
    gap = np.where(here, before - np.maximum(v["end_balance"], 0), 0)
    for k in ("principal", "chargeoff", "repurchase", "adjustment"):
        gap -= v[k]
    other_exit = (v["zero_code"] & (absee.BIT[2] | absee.BIT[3] | absee.BIT[4] | absee.BIT[5])) > 0
    all_gone = (v["end_balance"] <= 0) & (2 * np.maximum(v["principal"].astype(np.int64), 0) < before)
    written = np.cumsum(np.maximum(v["chargeoff"], 0), axis=1, dtype=np.int64) > 0
    kept = here & ~written & (v["repurchase"] == 0) & ~other_exit
    plain = kept & ~all_gone
    notes = {"paid_before_cutoff": 0, "paid_before_cutoff_cents": 0}
    early = plain[:, 0] & (gap[:, 0] > 100)
    if gap[early, 0].sum() > PAID_BEFORE_CUTOFF * max(1, opening.sum(dtype=np.int64)):
        notes = {"paid_before_cutoff": int(early.sum()), "paid_before_cutoff_cents": int(gap[early, 0].sum())}
        opening[early] -= gap[early, 0]
        gap[early, 0] = 0
    first = here.argmax(axis=1)
    rows = np.flatnonzero(here.any(axis=1) & (first > 0))
    rows = rows[kept[rows, first[rows]] & (gap[rows, first[rows]] > 0)]        # paid off before it was listed counts too
    at = first[rows]
    owed = np.round(opening[rows] * rate[rows] / 12 * at).astype(np.int64)
    v["principal"][rows, at] += gap[rows, at].astype(np.int32)
    v["interest"][rows, at] += owed.astype(np.int32)
    notes |= {"listed_late": len(rows), "paid_while_not_listed_cents": int(gap[rows, at].sum()), "interest_while_not_listed_cents": int(owed.sum())}
    gap[rows, at] = 0
    if lender in PRINCIPAL_IS_THE_DROP:
        notes["principal_matched_to_balance_cents"] = int(gap[plain].sum())
        v["principal"][plain] += gap[plain].astype(np.int32)
    return notes


def interest_left_out(h: History, opening: np.ndarray, rate: np.ndarray, lender: str, first_period: int) -> dict:
    """CarMax's files leave the interest blank on some loans that paid. In place.

    For 22 months about one loan in twenty shows principal paid and no interest, usually the same loans month
    after month, and its deals' reports have about 9% more interest than the files. Each of those loans is
    given interest at its own rate for the months since it last paid. With that, the files hold 98.7% of the
    interest in the reports, the same as in the year before.
    """
    v, here = h.values, h.present
    notes = {"interest_left_out_loans": 0, "interest_left_out_cents": 0}
    since, until = INTEREST_LEFT_OUT.get(lender, (0, -1))
    months = np.arange(here.shape[1])
    window = (first_period + months >= since) & (first_period + months <= until)
    if not window.any():
        return notes
    before = carried(h, opening).astype(np.int64)
    blank = here & window & (v["interest"] <= 0) & (v["principal"] > LEAST_PAYMENT) & (v["chargeoff"] <= 0) & (before > 0) & (rate[:, None] > 0)
    paid = here & ((v["principal"] > 0) | (v["interest"] > 0))
    last = np.maximum.accumulate(np.where(paid, months, -1), axis=1)
    last = np.concatenate([np.full((len(last), 1), -1), last[:, :-1]], axis=1)              # the payment before this one
    owed = np.where(blank, np.round(before * rate[:, None] / 12 * np.minimum(months - last, 12)), 0).astype(np.int64)
    v["interest"][blank] = owed[blank]
    return {"interest_left_out_loans": int(blank.any(axis=1).sum()), "interest_left_out_cents": int(owed.sum())}


def endings(h: History, opening: np.ndarray, late_at_start: np.ndarray) -> dict[str, np.ndarray]:
    """How and when each loan ended (docs/plan.md, section 5).

    A charge-off is $100 or more written off, or the code for one on a loan that still owed something.
    Smaller amounts are leftovers written off as a loan pays off. A balance that leaves through the
    adjustment column, with no loss and no code, was bought back: at Bridgecrest those balances add up to
    the takeouts and purchases in its reports. So was one that leaves with nothing to show for it at all:
    in BMW 2018-A those add up to the purchase payments in its reports.

    A loan that is missing from a later file was paid off in the first month it is missing, unless it was 60 or
    more days late. Four Honda files left out the loans that were paid off that month, and the reports have
    their balances as principal collected.
    """
    v, p = h.values, h.present
    n, t = p.shape
    first = lambda mask: np.where(mask.any(axis=1), mask.argmax(axis=1), t)              # t means never
    code = lambda k: (v["zero_code"] & absee.BIT[k]) > 0
    written = np.cumsum(np.maximum(v["chargeoff"], 0), axis=1, dtype=np.int64)
    before = carried(h, opening)
    owed = before >= LEAST_CHARGEOFF
    shown = v["principal"].astype(np.int64) + v["chargeoff"] + v["repurchase"]
    unpaid = np.maximum(before - shown, v["adjustment"])                 # what left through the adjustment column, or with nothing to show
    no_code = (v["zero_code"] & ~absee.BIT[99]) == 0
    taken = (unpaid >= LEAST_CHARGEOFF) & (2 * unpaid >= before) & (v["end_balance"] <= 0) & (v["chargeoff"] <= 0) & no_code & owed & p
    off = first(p & ((written >= LEAST_CHARGEOFF) & (v["chargeoff"] > 0) | code(4) & owed))
    removed = first(p & (code(2) | code(3) | code(5) | taken))
    # A payoff that bounced is not the end: the loan is paid off once it has no balance for good.
    balance_left = p & (v["end_balance"] > 0)
    last_owing = np.where(balance_left.any(axis=1), t - 1 - balance_left[:, ::-1].argmax(axis=1), -1)
    zero = first(p & ((v["end_balance"] <= 0) | code(1)) & (np.arange(t)[None, :] >= last_owing[:, None]))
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
    late = np.where(seen, v["days_late"][rows, last], late_at_start) >= SERIOUSLY_LATE
    how[left], when[left] = np.where(late, UNEXPLAINED, PAID_OFF)[left], np.where(late, last, last + 1)[left]
    never = ~seen                                                                          # gone before month 1 ended
    how[never], when[never] = np.where(late & (opening > 0), UNEXPLAINED, PAID_OFF)[never], 0
    still = how == OPEN
    when[still] = t - 1
    return {"ending": how, "end_month": when + 1, "last_month": np.where(seen, last + 1, 0).astype(np.int32)}


def settle(h: History, opening: np.ndarray) -> dict:
    """Follow each charged-off loan to the end, so that its balance adds up every month. In place.

    Once a loan is written off, its balance in, its payments, its loss and its balance out have to agree:

    - Some files repeat the charged-off amount later, with an adjustment that cancels it. It counts once.
    - Some loans come back with a balance. The whole charge-off is then taken back, which is what the
      lenders' own reports do, and whatever is missing from the balance has been paid. Santander books
      money it first showed as a recovery again as principal and interest that month, so that much comes
      off recoveries.
    - Principal collected on a loan that owes nothing reduces what was written off.

    A loan's charge-offs never add up to less than zero.
    """
    v = h.values
    rows = np.flatnonzero((v["chargeoff"] != 0).any(axis=1))
    notes = {"repeated_chargeoffs": 0, "repeated_chargeoff_cents": 0, "returned_loans": 0, "returned_cents": 0, "recoveries_booked_again_cents": 0}
    if len(rows):
        off, prin, rec, adj, fees, end = (v[k][rows].astype(np.int64) for k in ("chargeoff", "principal", "recovery", "adjustment", "interest", "end_balance"))
        fees, end, here = fees + v["other"][rows], np.maximum(end, 0), h.present[rows]
        written, recovered, balance = np.zeros(len(rows), np.int64), np.zeros(len(rows), np.int64), opening[rows].astype(np.int64)
        for t in range(off.shape[1]):
            x, paid, e = off[:, t].copy(), prin[:, t].copy(), end[:, t]
            done = here[:, t] & (written > 0) & (balance <= 0)              # written off, and nothing owed
            back = done & (e > 0)
            flat = done & (e <= 0)
            again = flat & (x > 0)
            notes["repeated_chargeoffs"] += int(again.sum())
            notes["repeated_chargeoff_cents"] += int(x[again].sum())
            notes["returned_loans"] += int(back.sum())
            notes["returned_cents"] += int(written[back].sum())
            x = np.where(back, -written, np.where(flat, -np.minimum(paid, written), x))
            paid = np.where(back, np.maximum(written - e, 0), np.where(flat, np.minimum(paid, written), paid))
            low = ~done & (x < -written)                                    # more taken back than was written off
            paid = np.where(low, paid + x + written, paid)
            x = np.where(low, -written, x)
            booked = np.where(back & (rec[:, t] >= 0), np.clip(np.minimum(recovered, paid + fees[:, t]), 0, None), 0)
            notes["recoveries_booked_again_cents"] += int(booked.sum())
            rec[:, t] -= booked
            off[:, t], prin[:, t] = x, paid
            adj[done, t] = 0
            written += x
            recovered = np.where(written > 0, recovered + rec[:, t], 0)
            balance = np.where(here[:, t], e, balance)
        for name, got in (("chargeoff", off), ("principal", prin), ("recovery", rec), ("adjustment", adj)):
            v[name][rows] = got.astype(np.int32)
    sale = v["repo_proceeds"]                                   # the same sale shown again month after month
    same = (sale[:, 1:] != 0) & (sale[:, 1:] == sale[:, :-1])
    notes["repeated_sales"] = int(same.sum())
    sale[:, 1:][same] = 0
    return notes


def cash(h: History, opening: np.ndarray, end: dict[str, np.ndarray], lender: str = "") -> dict:
    """The rest of the money columns, once it is known how each loan ended. In place.

    When a lender buys a loan back, the files show the balance leaving and not the price, which the
    deal's documents set at the balance: that amount goes in `repurchase` when the file leaves it blank.
    Ford, Ally and Fifth Third don't show it leaving either. The loan's last record still has the balance.
    And Volkswagen's reports count what it adjusts away at a payoff as a loss.
    """
    v = h.values
    rows = np.flatnonzero(end["ending"] == REMOVED)
    at = end["end_month"][rows] - 1
    before = np.where(at > 0, v["end_balance"][rows, np.maximum(at - 1, 0)], opening[rows]).astype(np.int64)
    price = before - v["principal"][rows, at] - v["chargeoff"][rows, at]
    v["end_balance"][rows, at] = 0                              # nothing is owed to the deal once the loan is gone
    blank = (v["repurchase"][rows, at] == 0) & (price > 0)
    v["repurchase"][rows[blank], at[blank]] = price[blank]
    v["adjustment"][rows[blank], at[blank]] = 0
    notes = dict(bought_back=int(blank.sum()), bought_back_cents=int(price[blank].sum()))
    if lender in ADJUSTMENT_IS_LOSS:
        lost = h.present & (v["adjustment"] > 0) & (v["end_balance"] <= 0)
        notes["adjusted_away_cents"] = int(v["adjustment"][lost].sum(dtype=np.int64))
        v["chargeoff"][lost] += v["adjustment"][lost]
        v["adjustment"][lost] = 0
    return notes


def sold_for(h: History, opening: np.ndarray, end: dict[str, np.ndarray]) -> dict:
    """What is still missing from a charged-off loan's balance came in as cash. In place.

    BMW takes the sale of the car off a loss before it files the loss, and Ally clears what is left of a
    charged-off loan in a later month. The losses of both match their reports without that money, so it
    was paid.
    """
    v = h.values
    rows = np.flatnonzero(end["ending"] == CHARGED_OFF)
    after = np.arange(1, h.present.shape[1] + 1)[None, :] >= end["end_month"][rows][:, None]
    gap = carried(h, opening)[rows].astype(np.int64) - np.maximum(v["end_balance"][rows], 0)
    for k in ("principal", "chargeoff", "repurchase", "adjustment"):
        gap -= v[k][rows]
    gap = np.where(h.present[rows] & after & (gap >= LEAST_CHARGEOFF), gap, 0)
    v["principal"][rows] += gap.astype(np.int32)
    return {"sold_before_the_loss_was_filed_cents": int(gap.sum())}


def dropped_out(h: History, opening: np.ndarray, rate: np.ndarray, end: dict[str, np.ndarray]) -> dict:
    """What a loan still owed when the files stopped listing it was paid, and so was a month's interest at its
    own rate. In place, `end` too. Runs once it is known how each loan ended."""
    v, last, t = h.values, end["last_month"], h.present.shape[1]
    n = np.arange(len(opening))
    owed = np.where(last > 0, v["end_balance"][n, np.maximum(last - 1, 0)], opening).astype(np.int64)
    rows = np.flatnonzero((end["ending"] == PAID_OFF) & (last < t) & (owed > 0))
    at = last[rows]                                             # the first month without it
    h.present[rows, at] = True
    v["principal"][rows, at], v["end_balance"][rows, at] = owed[rows], 0
    v["interest"][rows, at] = np.round(owed[rows] * rate[rows] / 12)
    end["last_month"][rows] = at + 1
    return {"dropped_out": len(rows), "dropped_out_cents": int(owed[rows].sum())}


def adds_up(h: History, opening: np.ndarray) -> dict:
    """How much balance leaves the pool with nothing to show for it, as a share of the pool: principal,
    losses, buybacks and adjustments should explain every change in a loan's balance.

    `money_missing` looks at each loan's whole life: what it opened with, less everything that was paid, lost
    or bought back, less what it still owed in the last file. A loan that vanishes counts there."""
    v = h.values
    gap = np.where(h.present, carried(h, opening).astype(np.int64) - np.maximum(v["end_balance"], 0), 0)
    for k in ("principal", "chargeoff", "repurchase", "adjustment"):
        gap -= v[k]
    pool = max(1, int(opening.sum(dtype=np.int64)))
    came = sum(v[k].sum(axis=1, dtype=np.int64) for k in ("principal", "chargeoff", "repurchase", "adjustment"))
    missing = opening - came - np.where(h.present[:, -1], np.maximum(v["end_balance"][:, -1], 0), 0)
    return {"unexplained_share": float(gap.sum() / pool), "unexplained_either_way": float(np.abs(gap).sum() / pool),
            "money_missing": float(np.abs(missing).sum() / pool),
            "adjusted_share": float(np.abs(v["adjustment"].astype(np.int64)).sum() / pool)}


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
    out = dict(notes, rules=RULES, brought_in=brought_in(h, opening))
    if "launch_balance" not in facts.column_names:              # stored when the launch file was also the whole pool
        known, launch = notes["launch_used"] and public(notes), facts.num_rows
        out["known_at_sale"] = float(known)
        facts = facts.drop_columns([c for c in ("in_launch_file",) if c in facts.column_names])
        facts = facts.append_column("in_launch_file", pa.array(np.full(launch, known)))
        facts = facts.append_column("launch_balance", pa.array(opening, mask=np.full(launch, not known)))
        facts = facts.append_column("launch_days_late", pa.array(facts["days_late_0"].to_numpy(), mask=np.full(launch, not known)))
    out.update(alike(h, opening, lender, notes.get("first_period", 0)))
    out.update(never_left(h, opening))
    rate = np.nan_to_num(facts["rate"].to_numpy(zero_copy_only=False).astype(float)) / 1e6
    rate = rate / (100 if _middle(facts["rate"]) > 0.6e6 else 1)
    out.update(balances_agree(h, opening, rate, lender))
    out.update(interest_left_out(h, opening, rate, lender, notes.get("first_period", 0)))
    out["opening_balance"] = int(opening.sum(dtype=np.int64))
    facts = facts.set_column(facts.column_names.index("opening_balance"), "opening_balance", pa.array(opening))
    end = endings(h, opening, facts["days_late_0"].to_numpy())  # dated by the file's own first charge-off
    out.update(settle(h, opening))
    out.update(cash(h, opening, end, lender))
    out.update(sold_for(h, opening, end))
    out.update(dropped_out(h, opening, rate, end))
    out.update(adds_up(h, opening))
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
