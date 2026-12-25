"""The files behind the charts, on invented numbers."""
import datetime as dt
import json

import pandas as pd
import pytest

from alf import config, cubes, sitedata

DAY = dt.date(2026, 12, 24)


@pytest.fixture
def lake(tmp_path, monkeypatch):
    """One deal of 10,000 loans over three months."""
    monkeypatch.setattr(cubes, "OUT", tmp_path)
    late = {0: (10_000, 0, 0, 0, 0), 1: (9_900, 39, 40, 10, 4), 2: (9_400, 300, 100, 25, 15), 3: (20, 0, 0, 0, 0)}
    rows = [(month, 5, bucket, n, n * 100) for month, counts in late.items() for bucket, n in enumerate(counts)]
    (tmp_path / "late").mkdir(), (tmp_path / "cash_rate_score").mkdir()
    pd.DataFrame(rows, columns=["month", "score_band", "bucket", "loans", "balance"]).to_parquet(tmp_path / "late" / "deal-2024-1.parquet")
    pd.DataFrame([(0, 0), (1, 7), (2, 30), (3, 900)], columns=["month", "charged_off_loans"]).to_parquet(tmp_path / "cash_rate_score" / "deal-2024-1.parquet")


def test_where_a_hundred_loans_stand_adds_up(lake):
    got = sitedata.hundred("deal-2024-1")
    assert got.sum(axis=1).tolist() == pytest.approx([1, 1, 1, 1]) and got.paying[0] == 1
    assert got.loc[2, ["charged_off", "late_60", "late_30", "paying", "gone"]].tolist() == pytest.approx([0.0037, 0.0040, 0.0100, 0.9700, 0.0123], abs=0.0008)


def test_a_status_under_thirty_loans_is_counted_with_the_next_better_one(lake):
    counts = (sitedata.hundred("deal-2024-1") * 10_000).round().astype(int)
    assert not ((counts > 0) & (counts < 30)).any(axis=None)
    # Month 1: 7 written off and 14 late 60 days join the 40 that were 30 to 59 days late.
    assert counts.loc[1, ["charged_off", "late_60", "late_30"]].tolist() == [0, 0, 61]
    # Month 3: the last 20 open loans are counted with the ones that are gone.
    assert counts.loc[3, ["paying", "charged_off"]].tolist() == [0, 937]


def test_a_small_status_is_found_in_a_deal_file(tmp_path):
    deal = {"loans": 10_000, "hundred": {"paying": [1, 0.9961], "charged_off": [0, 0.0039]}}
    (tmp_path / "ok.json").write_text(json.dumps(deal), encoding="utf-8")
    assert sitedata.small_groups(tmp_path) == []
    deal["hundred"]["charged_off"][1] = 0.0007
    (tmp_path / "ok.json").write_text(json.dumps(deal), encoding="utf-8")
    assert sitedata.small_groups(tmp_path) == ["ok.json.hundred.charged_off"]


def test_every_open_deal_says_when_its_forecast_was_made():
    forecast = {"made": DAY, "deal": "ally-2025-1", "age": 9, "net": 0.004, "at_12": 0.009, "at_60": 0.013, "low_60": 0.011, "high_60": 0.015, "low_12": 0.008, "high_12": 0.010, "benchmark_60": 0.014}
    deal = {"deal": "ally-2025-1", "name": "Ally 2025-1", "lender": "ally", "credit_group": "prime", "sold": dt.date(2025, 10, 9), "pool_left": 0.8, "published_life": None}
    both = pd.DataFrame([forecast, forecast | {"deal": "ally-2026-1", "made": dt.date(2027, 1, 23)}]), [deal, deal | {"deal": "ally-2026-1"}]
    row, later = sitedata.open_table(*both)
    assert (row["made"], later["made"]) == ("2026-12-24", "2027-01-23") and row["at_the_end"] == 0.013 and row["development_factor_at_the_end"] == 0.014
    assert sitedata.open_page(*both)["made"] == "2027-01-23"


@pytest.mark.parametrize("last, ended, reach", [(10, False, 48), (30, False, 54), (90, False, 96), (30, True, 48), (60, True, 60)])
def test_the_curves_of_an_open_deal_run_past_its_last_report(last, ended, reach):
    assert sitedata.reach(last, ended) == reach


def test_no_file_the_study_leaves_shows_a_small_group():
    """The site build checks site/data. The files in results/data are public too."""
    assert sitedata.small_groups(config.RESULTS_JSON.parent / "data") == []
