"""The figures known before any code was written, for the two deals used as case studies.

The report figures are read from trimmed copies of the two filings, so this runs anywhere. The loan counts
and the match with the loan files need the stored deals, and those tests are skipped without them.
"""
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from alf.ingest import deal_months as D
from alf.ingest import loans as L
from alf.ingest import reports
from alf.ingest import rules as R

FILED = {c["deal"]: c for c in json.loads((Path(__file__).parent / "fixtures" / "brief.json").read_text(encoding="utf-8"))}
KNOWN = {"exeter-2022-1": dict(charged_off=2_169_022.90, cum_net_loss=214_102_665.17, cum_net_loss_share=0.2456, filed="2026-12-01", period=2026 * 12 + 9, loans=41_259, larger=56_067),
         "santander-drive-2022-1": dict(charged_off=3_461_041.85, cum_net_loss=183_559_989.39, cum_net_loss_share=0.1012, filed="2025-10-15", period=2025 * 12 + 8, loans=78_284, larger=106_810)}
stored = pytest.mark.skipif(not all((R.POOL / f"{d}.parquet").exists() for d in KNOWN), reason="needs the stored deals")


@pytest.mark.parametrize("deal", KNOWN)
def test_the_reports_read_to_the_cent(deal):
    got, known = reports.read(deal.rsplit("-20", 1)[0], "\n".join(FILED[deal]["lines"])), KNOWN[deal]
    assert FILED[deal]["filed"] == known["filed"]
    assert (got["charged_off"], got["cum_net_loss"]) == (known["charged_off"], known["cum_net_loss"])
    assert got["cum_net_loss_share"] == pytest.approx(known["cum_net_loss_share"], abs=5e-5)


@stored
@pytest.mark.parametrize("deal", KNOWN)
def test_the_stored_deal_is_the_real_pool_and_not_the_preliminary_one(deal):
    """Both deals filed two pools on the day they were sold."""
    known = KNOWN[deal]
    files = {r["loans"]: r["role"] for r in pq.read_table(L.FILES / f"{deal}.parquet").to_pylist() if r["role"].startswith("launch")}
    assert files == {known["loans"]: "launch, used", known["larger"]: "launch, not used"}
    assert R.notes_of(deal)["loans"] == known["loans"] == pq.read_metadata(R.LOANS / f"{deal}.parquet").num_rows


@stored
@pytest.mark.parametrize("deal", KNOWN)
def test_the_stored_deal_matches_its_reports(deal):
    known = KNOWN[deal]
    row = next(r for r in pq.read_table(D.DEAL_MONTHS / f"{deal}.parquet").to_pylist() if r["period"] == known["period"])
    assert (row["charged_off"], row["cum_net_loss"]) == (known["charged_off"], known["cum_net_loss"])
    got = D.reconcile(deal)
    assert got["passes"] and got["months_missing"] == 0
    assert got["charge_offs_ours"] == pytest.approx(got["charge_offs_theirs"], rel=0.002)          # the plan allows 1%
