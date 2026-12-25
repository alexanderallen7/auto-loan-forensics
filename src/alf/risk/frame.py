"""One row per loan: what was public about it at the sale, and what became of it.

Ages are in months from the deal's cutoff date. A loan the lender took back was last seen open the month
before, unless it was taken out in the deal's last month: lenders code every loan that way when a deal is
called, so those count as open to the end, as they do in the returns. A loan that left the file with no
explanation was open in its last record.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .. import config, groups
from ..ingest import index as ix
from ..ingest import loans as L
from ..ingest import rules as R

STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD "
          "TN TX UT VT VA WA WV WI WY").split()
LENDERS = [x.slug for x in ix.LENDERS]
# Inputs, in the order of the columns. Everything here is in the loan file that was public at the sale.
FEATURES = ("score", "rate", "amount", "term", "since_made", "left_share", "pti", "ltv", "vehicle_value", "used", "vehicle_age",
            "co_borrower", "income_check", "job_check", "state", "days_late", "months_left", "subsidized", "vehicle_type", "lender")
AT = {name: i for i, name in enumerate(FEATURES)}
NONE, CHARGED_OFF, PAID_OFF = 0, 1, 2

SAME_LOAN = "hash(made_month, amount, term, rate, score, vehicle_value, model_year)"        # facts that stay the same when a loan moves to another deal
QUERY = """
select loan, rate / 1e6 rate, case when {score_ok} then score end score, amount / 100.0 amount, term, {cutoff_month} - made_month since_made,
       coalesce(nullif(launch_balance, 0), {balance}) * 1.0 / nullif(amount, 0) left_share, case when pti between 1 and 1000000 then pti / 1e6 end pti,
       case when vehicle_value > 0 then amount * 1.0 / vehicle_value end ltv, case when vehicle_value > 0 then vehicle_value / 100.0 end vehicle_value,
       nullif({used}, -1) used, case when model_year between 1980 and 2040 then made_month // 12 - model_year end vehicle_age, co_borrower,
       income_check, job_check, upper(state) state, coalesce(launch_days_late, {late}) days_late,
       coalesce(case when months_left_0 > 0 then months_left_0 end, term - ({cutoff_month} - made_month)) months_left,
       nullif({subsidized}, -1) subsidized, vehicle_type, opening_balance / 100.0 opening, ending, end_month, last_month,
       """ + SAME_LOAN + """ id
from read_parquet('{path}') where opening_balance > 0 {listed} {some} order by loan"""


@dataclass
class Loans:
    """One deal's loans, or a sample from many."""
    deal: np.ndarray                              # position of the deal
    loan: np.ndarray
    x: np.ndarray                                 # loan, input. Missing is nan
    event: np.ndarray                             # NONE, CHARGED_OFF or PAID_OFF
    age: np.ndarray                               # when it happened, or the last age the loan was seen open
    opening: np.ndarray                           # balance at cutoff, dollars
    id: np.ndarray                                # the same loan in two deals has the same number

    def __len__(self) -> int:
        return len(self.deal)

    @property
    def owed(self) -> np.ndarray:
        """Balance in the file that was public at the sale, dollars. Every forecast goes by this one. `opening` is for what happened."""
        return np.nan_to_num(self.x[:, AT["amount"]] * self.x[:, AT["left_share"]])

    def take(self, rows) -> "Loans":
        return Loans(**{k: v[rows] for k, v in self.__dict__.items()})


def join(parts: list[Loans]) -> Loans:
    return Loans(**{k: np.concatenate([getattr(p, k) for p in parts]) for k in Loans.__dataclass_fields__})


def outcome(ending: np.ndarray, end_month: np.ndarray, last_month: np.ndarray, months: int, first_months: int) -> tuple[np.ndarray, np.ndarray]:
    """What became of each loan, and the age it happened at or was last seen open. `months` is how many the deal has filed."""
    event = np.where(ending == R.CHARGED_OFF, CHARGED_OFF, np.where(ending == R.PAID_OFF, PAID_OFF, NONE)).astype(np.int8)
    until = np.where((ending == R.REMOVED) & (end_month < months), end_month - 1, np.where(ending == R.UNEXPLAINED, last_month, end_month))
    return event, np.where(until > 0, until - 1 + first_months, 0).astype(np.int16)


def load(deal: str, at: int, first_months: int, cutoff: dt.date, sample: int | None = None, threads: int = 2, folder: Path | None = None) -> Loans:
    """A deal's loans with a balance at cutoff, or the same number from every deal, drawn with a fixed seed."""
    some = "" if sample is None else f"qualify row_number() over (order by hash(loan * 7919 + {config.SEED})) <= {sample}"
    notes = R.notes_of(deal)
    if notes["known_at_sale"] and not (notes.get("known_filed") and notes["known_filed"] <= notes["sale"]):
        raise ValueError(f"{deal}: its loans are read from a file of {notes.get('known_filed')}, and it was sold on {notes['sale']}")
    # A blank in the file public at the sale is not filled in from a later one: a loan too new to show a balance still
    # owes what was borrowed, and a loan with no days late is not late. A deal with no such file is only used as history.
    unknown = {"balance": "amount", "late": "0"} if notes["known_at_sale"] else {"balance": "opening_balance", "late": "days_late_0"}
    query = QUERY.format(**unknown, path=str((folder or R.LOANS) / f"{deal}.parquet").replace("\\", "/"), score_ok=groups.SCORE_OK, used=groups.SQL["used"], subsidized=groups.SQL["subsidized"],
                         cutoff_month=cutoff.year * 12 + cutoff.month - 1, some=some,
                         listed="and in_launch_file" if notes["known_at_sale"] else "")          # a loan first seen after the sale was not known at it
    con = duckdb.connect(config={"threads": threads, "memory_limit": "1GB"})
    t = con.sql(query).df()
    x = np.full((len(t), len(FEATURES)), np.nan, np.float32)
    for name in FEATURES:
        if name == "state":
            x[:, AT[name]] = t.state.map({s: i for i, s in enumerate(STATES)}).to_numpy(np.float32)
        elif name == "lender":
            x[:, AT[name]] = LENDERS.index(deal.rsplit("-20", 1)[0])
        else:
            x[:, AT[name]] = pd.to_numeric(t[name]).to_numpy(np.float32, na_value=np.nan)
    event, age = outcome(t.ending.to_numpy(), t.end_month.to_numpy(int), t.last_month.to_numpy(int), notes["months"], first_months)
    return Loans(deal=np.full(len(t), at, np.int16), loan=t.loan.to_numpy(np.int32), x=x, event=event, age=age,
                 opening=t.opening.to_numpy(np.float32), id=t.id.to_numpy(np.uint64))


def written_off(deal: str, loan: np.ndarray, first_months: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every charge-off of some loans, and every one taken back: the loan's place in the list, the age it was filed for, dollars."""
    t = pq.read_table(R.MONTHS / f"{deal}.parquet", columns=["loan", "month", "chargeoff"], filters=[("chargeoff", "!=", 0)])
    number, month, cents = (t[c].to_numpy() for c in ("loan", "month", "chargeoff"))
    row = np.minimum(np.searchsorted(loan, number), len(loan) - 1)
    mine = loan[row] == number
    return row[mine], month[mine].astype(int) - 1 + first_months, cents[mine] / 100


def ages_public(deal: str, first_months: int) -> tuple[np.ndarray, np.ndarray]:
    """Filing days, in order, and the deal's age that each loan file brought it to."""
    t = pq.read_table(L.FILES / f"{deal}.parquet", columns=["filed", "role", "period"]).to_pylist()
    first = R.notes_of(deal)["first_period"]
    got = sorted((r["filed"], r["period"] - first + first_months) for r in t if r["role"] == "month")
    return np.array([np.datetime64(d) for d, _ in got], "datetime64[D]"), np.maximum.accumulate(np.array([a for _, a in got], int))


def age_known(filed: np.ndarray, ages: np.ndarray, day: dt.date) -> int:
    """The deal's age in the last loan file that was public before a day. Zero if there was none."""
    n = int(np.searchsorted(filed, np.datetime64(day), side="left"))
    return int(ages[n - 1]) if n else 0


def seen_before(id: np.ndarray, order: np.ndarray) -> np.ndarray:
    """Loans whose number is already in a deal that was sold earlier. `order` ranks each loan's deal by sale date."""
    by = np.lexsort((order, id))
    same = np.zeros(len(id), bool)
    same[1:] = id[by][1:] == id[by][:-1]
    first = np.maximum.accumulate(np.where(same, 0, np.arange(len(id))))
    out = np.zeros(len(id), bool)
    out[by] = same & (order[by] > order[by][first])
    return out


def label(event: np.ndarray, age: np.ndarray, horizon: int) -> tuple[np.ndarray, np.ndarray]:
    """Whether each loan was charged off by an age, and whether that is known. A loan that left the
    count before then is not treated as a good loan."""
    done = (event > 0) & (age <= horizon)
    return done & (event == CHARGED_OFF), done | (age >= horizon)
