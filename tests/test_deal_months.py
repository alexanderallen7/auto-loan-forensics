import datetime as dt
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from alf.ingest import deal_months as D
from alf.ingest import loans as L

MARCH = 2024 * 12 + 2


def month(n, **facts):
    base = dict(period=MARCH + n, net_loss=None, cum_net_loss=None, cum_net_loss_share=None, pool_end=1000.0, charged_off=None, other_loss=None, recovered=None)
    return base | facts


def test_a_running_total_is_added_up_where_the_report_gives_none():
    rows = D.fill([month(0, net_loss=10.0), month(1, net_loss=-4.0), month(2, net_loss=6.0)])
    assert [r["cum_net_loss"] for r in rows] == [10.0, 6.0, 12.0] and rows[2]["cum_basis"] == "sum of the months"


def test_a_missing_month_stops_the_running_total():
    rows = D.fill([month(0, net_loss=10.0), month(2, net_loss=6.0)])
    assert rows[0]["cum_net_loss"] == 10.0 and rows[1]["cum_net_loss"] is None


def test_a_last_report_of_zeros_keeps_the_losses():
    rows = D.fill([month(0, net_loss=5000.0, cum_net_loss=5000.0),
                   month(1, net_loss=0.0, cum_net_loss=0.0, pool_end=0.0, charged_off=700.0, recovered=200.0)])
    assert rows[1]["cum_net_loss"] == 5500.0 and rows[1]["cum_basis"] == "last total plus the month"


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """A deal of two months: what the loan files add up to, and what the reports say."""
    monkeypatch.setattr(D, "DEAL_MONTHS", tmp_path / "deal_months")
    monkeypatch.setattr(L, "FILES", tmp_path / "loan_files")

    def write(files, reports, loans=1000):
        for folder, rows, notes in ((L.FILES, files, {"loans": loans, "opening_balance": 100_000_000_00}), (D.DEAL_MONTHS, reports, None)):
            folder.mkdir(exist_ok=True)
            t = pa.Table.from_pylist(rows)
            pq.write_table(t.replace_schema_metadata({"notes": json.dumps(notes)}) if notes else t, folder / "deal-2024-1.parquet")
        return D.reconcile("deal-2024-1")
    return write


def files(off, recovered, written=None):
    return [{"period": MARCH + i, "role": "month", "pool_chargeoff": a * 100, "pool_written_off": (written or off)[i] * 100, "pool_recovery": b * 100, "end_balance": 0}
            for i, (a, b) in enumerate(zip(off, recovered))]


def reports(off, net, loans=1000):
    total, out = 0, []
    for i, (a, b) in enumerate(zip(off, net)):
        total += b
        out.append({"period": MARCH + i, "pool_original": 100e6, "loans_original": float(loans), "charged_off": float(a), "net_loss": float(b), "cum_net_loss": float(total), "pool_end": 0.0})
    return out


def test_a_deal_that_matches_its_reports_passes(stored):
    out = stored(files([600_000, 400_000], [100_000, 150_000]), reports([600_000, 401_000], [500_000, 260_000]))
    assert out["passes"] and out["charge_offs_ours"] == 1_000_000 and out["net_loss_theirs"] == 760_000


def test_a_missing_loan_file_month_is_caught(stored):
    out = stored(files([600_000, 0], [100_000, 0]), reports([600_000, 400_000], [500_000, 260_000]))
    assert not out["passes"] and out["charge_offs_pass"] is False


def test_the_wrong_pool_is_caught(stored):
    out = stored(files([600_000, 400_000], [100_000, 150_000]), reports([600_000, 400_000], [500_000, 250_000], loans=1359))
    assert not out["passes"] and out["loans_pass"] is False


def test_returned_loans_may_be_counted_either_way(stored):
    """Santander reports a charge-off and takes it back on another line. CarMax nets the two."""
    took_back = files([5_000_000, 3_000_000], [0, 0], written=[5_000_000, 3_400_000])
    assert stored(took_back, reports([5_000_000, 3_400_000], [5_000_000, 3_000_000]))["passes"]
    assert stored(took_back, reports([5_000_000, 3_000_000], [5_000_000, 3_000_000]))["passes"]


def test_a_filing_counts_from_the_day_it_was_accepted():
    assert D.period_of(dt.date(2024, 3, 31)) == MARCH
