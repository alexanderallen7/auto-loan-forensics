"""The raw tables for dbt, and that the dbt project uses the same definitions as the Python study."""
from __future__ import annotations

import datetime as dt
import re

import pandas as pd
import pyarrow.parquet as pq

import make_warehouse
from alf import config, groups, warehouse as W

PROJECT = (config.ROOT / "dbt" / "dbt_project.yml").read_text(encoding="utf-8")


def setting(name: str):
    value = re.search(rf"^\s+{name}: (\[[^\]]*\]|\d+)", PROJECT, re.M).group(1)
    return [int(x) for x in value.strip("[]").split(",")] if value.startswith("[") else int(value)


def test_dbt_uses_the_same_bands_and_limits_as_the_study():
    assert setting("rate_floors") == [round(e * 1_000_000) for e in config.RATE_EDGES] and setting("score_floors") == list(config.SCORE_EDGES)
    assert (setting("score_low"), setting("score_high")) == groups.SCORE_RANGE and (setting("subprime_below"), setting("prime_from")) == (config.SUBPRIME_BELOW, config.PRIME_FROM)
    assert setting("judge_months") == config.JUDGE_MONTHS and setting("smallest_group") == config.MIN_GROUP


def test_whole_numbers_keep_their_blanks():
    assert W.whole([1.005, None, float("nan"), 0.115], 100).tolist() == [100, pd.NA, pd.NA, 12]


def test_the_made_up_tables_have_the_columns_the_real_ones_do(monkeypatch):
    """CI runs dbt on the made-up tables, so they have to look like the real ones."""
    row = dict(deal="acme-2020-1", lender="acme", lender_name="Acme", cik=1, trust="Acme Trust", sold=dt.date(2020, 3, 12), cutoff=dt.date(2020, 2, 29), first_period=24242, first_months=1, months=40, last_period=24281,
               last_filed=dt.date(2025, 1, 15), ended=False, reconciles=True, keeps="bottom slice", first_stretch=0.9856, pool=1000.0, bought_after_loss=0.0, servicing_fee=0.03, recovery_scale=None, known_at_sale=1.0)
    monkeypatch.setattr(W.pricing, "yields_at", lambda days: [0.01 for _ in days])
    ours = W.deals_table(pd.DataFrame([row]))
    folder = make_warehouse.OUT
    assert set(ours.columns) == set(pq.read_schema(folder / "deals.parquet").names) and ours.recovery_scale_e6[0] == 1_000_000
    assert set(pq.read_schema(folder / "loans" / "loans-01.parquet").names) == {"deal", *W.LOAN_COLUMNS}
    assert set(pq.read_schema(folder / "deal_months.parquet").names) == {"deal", "period", "filed", "accession", *(f"{k}_cents" for k in W.CENTS)}
