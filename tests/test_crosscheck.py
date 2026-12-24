"""The comparison with LoanTape's delinquency rates, on two deals small enough to add up by hand."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from alf import crosscheck as X
from alf.results import Results

AUG, SEP = 2026 * 12 + 7, 2026 * 12 + 8
SUB, NONE = X.PRIME - 1, -1


@pytest.fixture
def lake(tmp_path, monkeypatch):
    """Deal a has been reporting since August. Deal b was sold with an August file, and first reports in September."""
    for folder in ("cubes/late", "files", "loans"):
        (tmp_path / folder).mkdir(parents=True)
    monkeypatch.setattr(X.cubes, "OUT", tmp_path / "cubes"), monkeypatch.setattr(X.L, "FILES", tmp_path / "files"), monkeypatch.setattr(X.R, "LOANS", tmp_path / "loans")
    monkeypatch.setattr(X.R, "notes_of", lambda deal: {"first_period": {"a": AUG, "b": SEP}[deal]}), monkeypatch.setattr(X.outside, "BENCHMARK", tmp_path / "theirs.parquet")
    late = lambda deal, rows: pd.DataFrame(rows, columns=["month", "score_band", "bucket", "balance"]).to_parquet(tmp_path / "cubes" / "late" / f"{deal}.parquet")
    late("a", [(0, X.PRIME, 0, 99_00), (1, X.PRIME, 0, 900_00), (1, X.PRIME, 3, 100_00), (1, SUB, 2, 500_00), (1, SUB, 0, 500_00), (1, SUB, -1, 77_00), (2, X.PRIME, 0, 800_00), (2, NONE, 3, 200_00)])
    late("b", [(1, X.PRIME, 0, 1000_00)])
    files = lambda deal, role, period: pd.DataFrame({"deal": [deal], "role": [role], "period": [period]}).to_parquet(tmp_path / "files" / f"{deal}.parquet")
    files("a", "launch, not used", AUG), files("b", "launch, used", AUG)
    loan = dict(launch_days_late=0, in_launch_file=True, score_type="FICO")
    pd.DataFrame([loan | dict(score=700, launch_balance=1000_00), loan | dict(score=600, launch_balance=600_00), loan | dict(score=600, launch_balance=400_00, launch_days_late=35),
                  loan | dict(score=700, launch_balance=5_00, in_launch_file=False)]).to_parquet(tmp_path / "loans" / "b.parquet")
    pd.DataFrame([loan | dict(score=700, launch_balance=1_00)]).to_parquet(tmp_path / "loans" / "a.parquet")
    theirs = [("All", 4000.0, (500 + 100 + 400) / 4000, 100 / 4000), ("Prime", 2000.0, 100 / 2000, 100 / 2000), ("Subprime", 2000.0, 900 / 2000, 0.0)]
    pd.DataFrame([dict(month=dt.date(2026, 8, 1), segment=s, loans=1, balance=b, late_30=x, late_60=y) for s, b, x, y in theirs]).to_parquet(tmp_path / "theirs.parquet")
    return tmp_path


def test_months_are_calendar_months_and_the_cutoff_is_not_one(lake):
    got = X.ours(["a", "b"])
    assert got.loc[("All", AUG), "balance"] == 2000.0 and got.loc[("All", AUG), "late_30"] == pytest.approx(0.3) and got.loc[("All", AUG), "late_60"] == pytest.approx(0.05)
    assert got.loc[("Subprime", AUG), "late_30"] == pytest.approx(0.5) and got.loc[("Prime", SEP), "balance"] == 1800.0 and got.loc[("Unscored", SEP), "late_60"] == 1.0


def test_only_the_files_put_up_at_a_sale_are_added(lake):
    got = X.sale_files(["a", "b"]).set_index("group")
    assert got.period.unique().tolist() == [AUG] and got.loc["Prime", "balance"] == 1000.0 and got.loc["Subprime", "balance"] == 1000.0
    assert got.loc["Subprime", "late_30"] == 400.0 and got.loc["Subprime", "late_60"] == 0.0


def test_the_two_ways_of_counting_are_both_registered(lake, tmp_path):
    """Counted here, a deal starts at the first month after its sale. LoanTape's totals fit a count that starts with the sale's own file."""
    res = Results(tmp_path / "results.json")
    X.loantape(res, ["a", "b"])
    value = lambda key: res.entries[f"crosscheck.{key}"]["value"]
    assert value("months") == 1 and value("all.balance") == pytest.approx(0.5) and value("all.balance_their_way") == pytest.approx(1.0)
    assert res.text("crosscheck.all.late_30.average_gap") == "5.00 points" and value("all.late_30.average_gap") == pytest.approx(0.3 - 0.25) and value("all.late_30_their_way.average_gap") == pytest.approx(0.0)
    assert value("subprime.late_30_their_way.widest_year") == pytest.approx(0.0) and value("prime.late_60.widest_year") == pytest.approx(0.05)


def test_the_comparison_with_the_reports_skips_deals_that_give_none(tmp_path):
    res = Results(tmp_path / "r.json")
    row = lambda ours, theirs, passes: {"charge_offs_ours": ours, "charge_offs_theirs": theirs, "charge_offs_pass": passes, "net_loss_ours": ours, "net_loss_theirs": theirs, "net_loss_pass": passes}
    X.reports(res, [row(101e6, 100e6, True), row(300e6, 300e6, True), row(5e6, None, None)])
    assert res.value("crosscheck.charge_offs.deals") == 2 and res.text("crosscheck.charge_offs.ours") == "$401.0 million" and res.value("crosscheck.net_loss.middle_gap") == pytest.approx(0.005)
