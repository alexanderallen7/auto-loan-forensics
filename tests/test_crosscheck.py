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


def test_interest_everything_collected_and_missing_money_are_added_up(tmp_path):
    res = Results(tmp_path / "r.json")
    row = lambda kind, ours, theirs, missing: {"charge_offs_ours": 1.0, "charge_offs_theirs": 1.0, "charge_offs_pass": True, "net_loss_ours": 1.0, "net_loss_theirs": 1.0, "net_loss_pass": True,
                                               "came_in": kind, "came_in_ours": ours, "came_in_theirs": theirs, "money_missing": missing, "pool": 500e6,
                                               "principal_ours": 10 * ours, "principal_theirs": 0.0 if kind is None else 10 * theirs}
    X.reports(res, [row("interest", 101e6, 100e6, 0.001), row("interest", 303e6, 300e6, 0.0), row("collected", 95e6, 100e6, 0.002), row(None, 0.0, 0.0, 0.0)])
    assert [res.text(f"crosscheck.interest.{k}") for k in ("ours", "theirs", "deals", "gap")] == ["$404.0 million", "$400.0 million", "2", "1.0%"]
    assert res.text("crosscheck.collected.deals") == "1" and res.value("crosscheck.collected.gap") == pytest.approx(0.05)
    assert res.text("crosscheck.principal.deals") == "3" and res.text("crosscheck.principal.theirs") == "$5.0 billion" and res.value("crosscheck.principal.gap") == pytest.approx(1 / 500)
    assert res.value("crosscheck.missing.share") == pytest.approx(0.00075) and res.text("crosscheck.missing.worst") == "0.20%"


def test_a_lender_that_stops_counting_days_once_the_car_is_back_is_found(tmp_path, monkeypatch):
    """Lender A's loans show no days late after the car is taken back. Lender B's go on counting."""
    monkeypatch.setattr(X.R, "MONTHS", tmp_path), monkeypatch.setattr(X.config, "MIN_GROUP", 2)
    back, not_back = 1, 0
    month = lambda deal, rows: pd.DataFrame(rows, columns=["balance", "days_late", "flags"]).assign(loan=range(len(rows)), month=1).to_parquet(tmp_path / f"{deal}.parquet")
    month("a-1", [(900_00, 0, not_back), (60_00, 75, not_back), (20_00, 0, back), (10_00, -1, back), (0, 0, back)])
    month("b-1", [(900_00, 0, not_back), (60_00, 75, not_back), (30_00, 95, back | 2), (10_00, 0, back)])
    month("c-1", [(900_00, 0, not_back), (50_00, 0, back)])                                                          # one loan is too few to show
    month("d-1", [(900_000, 0, not_back), (600_000, 75, not_back), (300, 0, back), (300, 0, back)])                  # nothing to speak of
    deals = pd.DataFrame({"deal": ["a-1", "b-1", "c-1", "d-1"], "lender": ["a", "b", "c", "d"], "lender_name": ["Lender A", "Lender B", "Lender C", "Lender D"]})
    res = Results(tmp_path / "r.json")
    t = X.taken_back(res, deals).set_index("lender")
    assert t.loc["a", "uncounted"] == pytest.approx(30 / 990) and t.loc["a", "late_60"] == pytest.approx(60 / 990) and t.loc["a", "stops"]
    assert t.loc["b", "late_60"] == pytest.approx(90 / 1000) and not t.loc[["b", "c", "d"], "stops"].any()
    assert res.value("crosscheck.taken_back.lenders") == 1 and (res.value("crosscheck.taken_back.names"), res.text("crosscheck.taken_back.names")) == ("a", "Lender A")
    assert res.text("crosscheck.taken_back.a.uncounted") == "3.03%" and "crosscheck.taken_back.b.uncounted" not in res.entries and res.text("crosscheck.taken_back.most.name") == "Lender A"
