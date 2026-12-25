"""Writes the small raw tables in tests/fixtures/warehouse that CI runs the dbt project on. Every loan is made up."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

from alf import config

OUT = Path(__file__).parent / "fixtures" / "warehouse"
MONTHS, LOANS = 40, 900
SOLD_FIRST = {"bolt": 30}                          # percent of a bad loan's balance
AHEAD = "acme-2021-1"                              # its newest loan file is a month ahead of its reports
DEALS = [("acme-2020-1", "Acme 2020-1", "acme", "Acme", dt.date(2020, 3, 12), 0.19, 570, 0.30), ("acme-2021-1", "Acme 2021-1", "acme", "Acme", dt.date(2021, 4, 15), 0.17, 585, None),
         ("bolt-2021-a", "Bolt 2021-A", "bolt", "Bolt", dt.date(2021, 9, 9), 0.06, 750, 0.02)]


def band(values, edges) -> np.ndarray:
    return np.searchsorted(np.asarray(edges)[1:], values, side="right")


def one(rng, deal: str, rate: float, score: int, sold: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The deal's loans and its loan-by-month table, in cents. A lender can book `sold` percent of a bad loan's balance as principal
    when the car is sold, and write off the rest."""
    n = LOANS
    loans = pd.DataFrame({"deal": deal, "loan": np.arange(n), "opening_balance": rng.integers(400_000, 3_500_000, n), "rate": (rng.normal(rate, 0.03, n).clip(0.02, 0.29) * 1e6).astype(int),
                          "score": rng.normal(score, 45, n).clip(400, 850).astype(int), "term": rng.choice([48, 60, 72], n), "new_used": rng.choice([1, 2], n), "subvented": rng.choice([1, 2], n, p=[0.9, 0.1]), "days_late_0": 0})
    loans.loc[rng.random(n) < 0.04, "score"] = None
    loans["amount"], loans["vehicle_value"] = loans.opening_balance + 100_000, loans.opening_balance
    dies = np.where(rng.random(n) < 0.25 * (720 - loans.score.fillna(600)).clip(20, 300) / 150, rng.integers(4, MONTHS, n), 999)
    leaves = np.where((dies == 999) & (rng.random(n) < 0.5), rng.integers(6, MONTHS, n), 999)
    balance, rows = loans.opening_balance.to_numpy().astype(np.int64), []
    for m in range(1, MONTHS + 1):
        behind = (dies - m <= 2) & (dies >= m) & (balance > 0)
        interest = np.where(behind, 0, balance * loans.rate.to_numpy() // 12_000_000)
        first = np.where(dies == m, balance * sold // 100, 0)
        off = np.where(dies == m, balance - first, 0)
        principal = first + np.where(leaves == m, balance, np.where(behind, 0, np.minimum(balance, loans.opening_balance.to_numpy() // 60)))
        back = np.where(dies == m - 3, loans.opening_balance.to_numpy() // 4, 0)
        balance = balance - off - principal
        rows.append(pd.DataFrame({"loan": loans.loan, "month": m, "balance": balance, "late": np.where((dies - m <= 1) & (dies > m), balance, 0), "interest": interest, "principal": principal, "recovery": back, "chargeoff": off, "first": first, "gone": (dies == m).astype(int)}))
    months = pd.concat(rows, ignore_index=True)
    total = months.groupby("loan")[["interest", "principal", "chargeoff", "recovery"]].sum()
    loans["ending"], loans["end_month"] = np.where(dies < 999, 1, np.where(leaves < 999, 2, 0)), np.minimum(np.minimum(dies, leaves), MONTHS)
    for c in total:
        loans[f"total_{c}"] = total[c].to_numpy()
    loans["total_repurchase"], loans["last_balance"] = 0, balance
    return loans, months


def main() -> None:
    rng, tables = np.random.default_rng(1), {k: [] for k in ("deals", "deal_months", "file_months", "forecasts", "forecast_curves", "group_months", "loans")}
    for deal, name, lender, lender_name, sold, rate, score, life in DEALS:
        loans, months = one(rng, deal, rate, score, SOLD_FIRST.get(lender, 0))
        first, pool = sold.year * 12 + sold.month - 1, int(loans.opening_balance.sum())
        tables["loans"].append(loans)
        tables["deals"].append(dict(deal=deal, deal_name=name, lender=lender, lender_name=lender_name, cik=1, trust=f"{name} Trust", sold=sold, cutoff=sold.replace(day=1) - dt.timedelta(days=1), first_period=first, first_months=1, months=MONTHS,
                                    last_period=first + MONTHS - 1, last_filed=dt.date(2025, 1, 15), ended=False, reconciles=True, keeps="bottom slice" if life else "a slice of every class", first_stretch_e4=9856, pool_cents=pool,
                                    bought_after_loss_cents=0, servicing_fee_e6=30_000, recovery_scale_e6=980_000, known_at_sale_e6=1_000_000, treasury_e6=12_345))
        whole = months.groupby("month")[["balance", "late", "interest", "principal", "recovery", "chargeoff", "first"]].sum().reset_index()
        opened = pd.DataFrame([dict(month=0, balance=pool, late=0, interest=0, principal=0, recovery=0, chargeoff=0, first=0)])
        files = pd.concat([opened, whole], ignore_index=True)
        open_loans = np.r_[len(loans), months[months.balance > 0].groupby("month").size().reindex(range(1, MONTHS + 1), fill_value=0)]
        tables["file_months"].append(pd.DataFrame({"deal": deal, "month": files.month, "open_loans": open_loans, "balance_cents": files.balance, "late_60_cents": files.late, "interest_cents": files.interest, "principal_cents": files.principal,
                                                   "charged_off_cents": files.chargeoff, "recovered_cents": files.recovery, "bought_back_cents": 0, "sold_first_cents": files["first"]}))
        net = whole.chargeoff - whole.recovery * 98 // 100
        tables["deal_months"].append(pd.DataFrame({"deal": deal, "period": first + whole.month - 1, "filed": [dt.date((first + m) // 12, (first + m) % 12 + 1, 15) for m in whole.month], "accession": "0000000000-00-000000",
                                                   "charged_off_cents": whole.chargeoff, "recovered_cents": whole.chargeoff - net, "net_loss_cents": net, "cum_net_loss_cents": net.cumsum(), "pool_end_cents": whole.balance})[:MONTHS - (deal == AHEAD)])
        tables["forecasts"].append(dict(deal=deal, filed=sold, keeps=tables["deals"][-1]["keeps"], published=life is not None, life_e6=int(life * 1e6) if life else None, to_call_e6=None, timing=None, link=None))
        if life:
            tables["forecast_curves"].append(pd.DataFrame({"deal": deal, "month": range(97), "share_e7": [int(life * 1e7 * min(m, 48) / 48) for m in range(97)]}))
        cells = loans.assign(rate_band=band(loans.rate / 1e6, config.RATE_EDGES), score_band=np.where(loans.score.isna(), -1, band(loans.score.fillna(0), config.SCORE_EDGES)), subsidized=(loans.subvented != 1).astype(int))
        keys = ["rate_band", "score_band", "subsidized"]
        start = cells.assign(promised=cells.opening_balance * cells.rate // 1_000_000).groupby(keys).agg(loans=("loan", "size"), balance_cents=("opening_balance", "sum"), promised_cents=("promised", "sum")).reset_index().assign(month=0)
        later = months.merge(cells[["loan", *keys]], on="loan").assign(open=lambda d: (d.balance > 0).astype(int)).groupby(["month", *keys]).agg(loans=("open", "sum"), balance_cents=("balance", "sum"), late_60_cents=("late", "sum"), interest_cents=("interest", "sum"),
            principal_cents=("principal", "sum"), recovered_cents=("recovery", "sum"), charged_off_cents=("chargeoff", "sum"), charged_off_loans=("gone", "sum")).reset_index()
        tables["group_months"].append(pd.concat([start, later]).assign(deal=deal, bought_back_cents=0))
    whole = [c for c in ("loans", "balance_cents", "late_60_cents", "interest_cents", "principal_cents", "recovered_cents", "bought_back_cents", "charged_off_cents", "charged_off_loans", "promised_cents")]
    for name, parts in tables.items():
        t = pd.DataFrame(parts) if isinstance(parts[0], dict) else pd.concat(parts, ignore_index=True)
        if name == "group_months":
            t = t[["deal", "month", "rate_band", "score_band", "subsidized", *whole]].fillna(0).astype({c: "int64" for c in whole})
        t = t.astype({c: "Int64" for c in ("score", "life_e6", "to_call_e6") if c in t}).astype({c: "string" for c in ("timing", "link") if c in t})
        path = OUT / "loans" / "loans-01.parquet" if name == "loans" else OUT / f"{name}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        t.to_parquet(path, index=False, compression="zstd")


if __name__ == "__main__":
    main()
