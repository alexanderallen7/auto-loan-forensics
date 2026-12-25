"""The raw tables dbt starts from, the same files on the laptop and on Databricks.

Money is in whole cents, rates and shares in millionths. Whole numbers add up to the same total in any
order, so two databases can be compared to the last digit.

  deals            one row per deal: who, when, how large, and the settings that came from its reports
  loans            one row per loan, only the columns the models use, in files of up to 50 deals
  deal_months      one row per deal and month, from the deal's own report
  file_months      the same months added up from the loan files
  forecasts        what each lender published about losses before the sale
  forecast_curves  the same by month since the cutoff, level after the last month published
  group_months     the loan-by-month table added up by deal, month, rate band, score band and subsidy
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import config, cubes, jobs, pricing
from .foresight import published_curve
from .ingest import deal_months as D
from .ingest import forecasts as F
from .ingest import rules as R
from .overview import deal_name

OUT = config.DATA / "warehouse"
DEALS_A_FILE = 50
LOAN_COLUMNS = ("loan", "opening_balance", "rate", "score", "term", "amount", "vehicle_value", "new_used", "subvented", "days_late_0", "ending", "end_month",
                "total_interest", "total_principal", "total_chargeoff", "total_recovery", "total_repurchase", "last_balance")
FILE_MONTHS = ("deal", "month", "open_loans", "balance_cents", "late_60_cents", "interest_cents", "principal_cents", "charged_off_cents", "recovered_cents", "bought_back_cents", "sold_first_cents")
CENTS = {"charged_off": "charged_off", "recovered": "recovered", "net_loss": "net_loss", "cum_net_loss": "cum_net_loss", "pool_end": "pool_end"}


def whole(values, unit: float) -> pd.array:
    """A column in whole units, with blanks kept as blanks."""
    v = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(float)
    return pd.array([None if x != x else int(round(x * unit)) for x in v], dtype="Int64")


def plain(curve) -> list | None:
    return None if curve is None or isinstance(curve, float) else [float(x) for x in curve]


def deals_table(deals: pd.DataFrame) -> pd.DataFrame:
    t = deals[["deal", "lender", "lender_name", "cik", "trust", "sold", "cutoff", "first_period", "first_months", "months", "last_period", "last_filed", "ended", "reconciles", "keeps"]].copy()
    t.insert(1, "deal_name", [deal_name(d, a, b) for d, a, b in zip(deals.deal, deals.lender, deals.lender_name)])
    t["first_stretch_e4"], t["pool_cents"], t["bought_after_loss_cents"] = whole(deals.first_stretch, 1e4), whole(deals["pool"], 100), whole(deals.bought_after_loss, 100)
    t["servicing_fee_e6"], t["recovery_scale_e6"] = whole(deals.servicing_fee, 1e6), whole(pd.to_numeric(deals.recovery_scale).fillna(1.0), 1e6)
    t["known_at_sale_e6"], t["treasury_e6"] = whole(deals.known_at_sale, 1e6), whole(pricing.yields_at(deals.cutoff), 1e6)
    return t


def report_months(names: list[str]) -> pd.DataFrame:
    parts = []
    for name in names:
        t = pq.read_table(D.DEAL_MONTHS / f"{name}.parquet", columns=["deal", "period", "filed", "accession", *CENTS]).to_pandas()
        parts.append(t.drop_duplicates("period", keep="last"))
    t = pd.concat(parts, ignore_index=True)
    return pd.DataFrame({"deal": t.deal, "period": t.period.astype(int), "filed": t.filed, "accession": t.accession, **{f"{k}_cents": whole(t[v], 100) for k, v in CENTS.items()}})


def file_months(names: list[str]) -> pd.DataFrame:
    """The loan files by month, with the balance 60 or more days late. Month 0 is the cutoff. `sold_first` is principal booked in the
    month a loan was charged off. Ford, BMW and a few others book the sale of the car there and write off only the rest."""
    con = duckdb.connect()
    files = lambda folder: "[" + ", ".join("'" + str(folder / f"{d}.parquet").replace("\\", "/") + "'" for d in names) + "]"
    deal = "parse_filename(filename, true)"
    return con.sql(f"""
        with late as (select {deal} deal, "month", sum(loans) filter (bucket >= 0)::bigint open_loans, sum(balance) filter (bucket >= 0)::bigint balance_cents, coalesce(sum(balance) filter (bucket >= 3), 0)::bigint late_60_cents
                      from read_parquet({files(cubes.OUT / 'late')}, filename = true) group by all),
             first as (select {deal} deal, "month", sum(sold_first)::bigint sold_first from read_parquet({files(cubes.OUT / 'cash_rate_score')}, filename = true) group by all),
             pool as (select deal, "month"::smallint "month", interest, principal, chargeoff, recovery, repurchase from read_parquet({files(R.POOL)}))
        select deal, "month"::int "month", open_loans, balance_cents, late_60_cents, coalesce(interest, 0)::bigint interest_cents, coalesce(principal, 0)::bigint principal_cents,
               coalesce(chargeoff, 0)::bigint charged_off_cents, coalesce(recovery, 0)::bigint recovered_cents, coalesce(repurchase, 0)::bigint bought_back_cents,
               coalesce(sold_first, 0)::bigint sold_first_cents
        from late left join pool using (deal, "month") left join first using (deal, "month") order by all""").df()


def group_months(names: list[str], out: Path) -> int:
    con = duckdb.connect()
    files = "[" + ", ".join("'" + str(cubes.OUT / "cash_rate_score" / f"{d}.parquet").replace("\\", "/") + "'" for d in names) + "]"
    con.sql(f"""copy (select parse_filename(filename, true) deal, "month"::int "month", rate_band::int rate_band, score_band::int score_band, subsidized::int subsidized, loans::bigint loans,
                balance balance_cents, late_balance late_60_cents, interest interest_cents, principal principal_cents, recovery recovered_cents, repurchase bought_back_cents,
                chargeoff charged_off_cents, charged_off_loans::bigint charged_off_loans, promised promised_cents
                from read_parquet({files}, filename = true) order by all) to '{str(out).replace(chr(92), '/')}' (format parquet, compression zstd)""")
    return pq.ParquetFile(out).metadata.num_rows


def loans(names: list[str], folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    total, keep = 0, set()
    con = duckdb.connect(config={"threads": config.threads(), "memory_limit": "3GB"})
    for i in range(0, len(names), DEALS_A_FILE):
        some, path = names[i:i + DEALS_A_FILE], folder / f"loans-{i // DEALS_A_FILE + 1:02d}.parquet"
        files = "[" + ", ".join("'" + str(R.LOANS / f"{d}.parquet").replace("\\", "/") + "'" for d in some) + "]"
        con.sql(f"""copy (select parse_filename(filename, true) deal, {', '.join(f'{c}::bigint {c}' for c in LOAN_COLUMNS)} from read_parquet({files}, filename = true) order by deal, loan)
                    to '{str(path).replace(chr(92), '/')}' (format parquet, compression zstd, row_group_size 1000000)""")
        total += pq.ParquetFile(path).metadata.num_rows
        keep.add(path.name)
    for old in folder.glob("*.parquet"):                        # a run with more deals left more files
        if old.name not in keep:
            old.unlink()
    return total


def build(deals: pd.DataFrame, told: list[dict], out: Path = OUT) -> dict[str, int]:
    out.mkdir(parents=True, exist_ok=True)
    names, sizes = sorted(deals.deal), {}

    def put(name: str, t: pd.DataFrame) -> None:
        pq.write_table(pa.Table.from_pandas(t, preserve_index=False), out / f"{name}.parquet", compression="zstd")
        sizes[name] = len(t)

    put("deals", deals_table(deals).sort_values("deal"))
    put("deal_months", report_months(names).sort_values(["deal", "period"]))
    put("file_months", file_months(names))
    told = pd.DataFrame([r for r in told if r["deal"] in set(names)])
    put("forecasts", pd.DataFrame({"deal": told.deal, "filed": told.filed, "keeps": told.keeps, "published": told.published.astype(bool), "life_e6": whole(told.life, 1e6), "to_call_e6": whole(told.to_call, 1e6),
                                   "timing": told.timing, "link": told.link}).sort_values("deal"))
    told, curves = {r["deal"]: r for r in told.to_dict("records")}, []
    for r in deals.sort_values("deal").itertuples():
        curve = published_curve({**told.get(r.deal, {}), "curve": plain(told.get(r.deal, {}).get("curve"))}, r.cutoff, r.sold)
        curves += [] if curve is None else [{"deal": r.deal, "month": m, "share_e7": int(round(x * 1e7))} for m, x in enumerate(curve)]
    put("forecast_curves", pd.DataFrame(curves))
    sizes["group_months"] = group_months(names, out / "group_months.parquet")
    sizes["loans"] = loans(names, out / "loans")
    return sizes


def run(deals: pd.DataFrame) -> None:
    sizes = build(deals, pq.read_table(F.OUT).to_pylist())
    jobs.say("raw tables for dbt: " + ", ".join(f"{k} {v:,}" for k, v in sizes.items()))
