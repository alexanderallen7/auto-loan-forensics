"""The form index reader and the list of deals, on rows laid out like the SEC's own file."""
from __future__ import annotations

import datetime as dt

import pytest

from alf.ingest import index as ix


def row(form: str, name: str, cik: int, filed: str, accession: str) -> str:
    return f"{form:<17}{name:<62}{cik:<12}{filed:<12}edgar/data/{cik}/{accession}.txt         "


INDEX = "\n".join([
    "Description:           Master Index of EDGAR Dissemination Feed by Form Type",
    "Form Type   Company Name                                                  CIK         Date Filed  File Name",
    "-" * 140,
    row("10-D", "Exeter Automobile Receivables Trust 2022-1", 1907570, "2022-04-01", "0001907570-22-000004"),
    row("10-D", "EFCAR, LLC", 1539012, "2022-04-01", "0001907570-22-000004"),
    row("10-Q", "Exeter Automobile Receivables Trust 2022-1", 1907570, "2022-04-01", "0001907570-22-000009"),
    row("424B5", "Exeter Automobile Receivables Trust 2022-1", 1907570, "2022-02-10", "0001907570-22-000002"),
    row("ABS-EE", "BENCHMARK 2022-B32 Mortgage Trust", 1900001, "2022-02-10", "0001900001-22-000001"),
    row("ABS-EE", "EFCAR, LLC", 1539012, "2022-02-08", "0001907570-22-000001"),
    row("ABS-EE", "Exeter Automobile Receivables Trust 2022-1", 1907570, "2022-02-08", "0001907570-22-000001"),
    row("ABS-EE", "GM Financial Automobile Leasing Trust 2022-1", 1900002, "2022-02-10", "0001900002-22-000001"),
    row("ABS-EE", "Some New Auto Receivables Trust 2022-1", 1900003, "2022-02-10", "0001900003-22-000001"),
    row("ABS-EE/A", "Exeter Automobile Receivables Trust 2022-1", 1907570, "2022-02-09", "0001907570-22-000003"),
])


def test_index_rows_are_read_by_column():
    got = ix.parse(INDEX)
    assert got.num_rows == 9                                          # the 10-Q is not one of ours
    first = got.to_pylist()[0]
    assert first == {"form": "10-D", "name": "Exeter Automobile Receivables Trust 2022-1", "cik": 1907570,
                     "filed": dt.date(2022, 4, 1), "accession": "0001907570-22-000004"}
    assert ix.parse("nothing here").num_rows == 0


def test_each_filing_is_kept_once_and_for_the_trust():
    rows, deals, out, look = ix.sort_out(ix.parse(INDEX))
    assert deals == {1907570: ix.Trust("exeter-2022-1", "exeter", "2022-1", 2022)}
    assert sorted(rows["accession"].to_pylist()) == [f"0001907570-22-00000{i}" for i in (1, 2, 3, 4)]
    assert set(rows["cik"].to_pylist()) == {1907570}
    assert out == {"leases": 1, "look at by hand": 1, "other assets, mostly commercial mortgages": 1}
    assert look == ["Some New Auto Receivables Trust 2022-1"]


@pytest.mark.parametrize("name, deal", [
    ("Santander Drive Auto Receivables Trust 2022-1", "santander-drive-2022-1"),
    ("Drive Auto Receivables Trust 2021-1", "drive-2021-1"),
    ("EXETER SELECT AUTOMOBILE RECEIVABLES TRUST 2025-1", "exeter-select-2025-1"),
    ("Bridgecrest Lending Auto Securitization Trust 2024-1", "bridgecrest-2024-1"),
    ("AmeriCredit Automobile Receivables Trust 2021-2", "americredit-2021-2"),
    ("Carvana Auto Receivables Trust 2021-N3", "carvana-2021-n3"),
    ("CarMax Auto Owner Trust 2022-1", "carmax-2022-1"),
    ("CarMax Select Receivables Trust 2024-A", "carmax-select-2024-a"),
    ("GM Financial Consumer Automobile Receivables Trust 2022-1", "gm-financial-2022-1"),
    ("Ford Credit Auto Owner Trust 2022-A", "ford-2022-a"),
    ("Toyota Auto Receivables 2022-A Owner Trust", "toyota-2022-a"),
    ("Honda Auto Receivables 2022-1 Owner Trust", "honda-2022-1"),
    ("Nissan Auto Receivables 2022-A Owner Trust", "nissan-2022-a"),
    ("World Omni Select Auto Trust 2023-A", "world-omni-select-2023-a"),
    ("World Omni Auto Receivables Trust 2022-A", "world-omni-2022-a"),
    ("Mercedes-Benz Auto Receivables Trust 2022-1", "mercedes-benz-2022-1"),
    ("Volkswagen Auto Loan Enhanced Trust 2021-1", "volkswagen-2021-1"),
    ("BMW Vehicle Owner Trust 2022-A", "bmw-2022-a"),
])
def test_deals_are_named_from_the_trust(name, deal):
    assert ix.trust_of(name).deal == deal


@pytest.mark.parametrize("name, reason", [
    ("Mercedes-Benz Auto Lease Trust 2021-A", "leases"),
    ("World Omni Automobile Lease Securitization Trust 2022-A", "leases"),
    ("Harley-Davidson Motorcycle Trust 2022-A", "motorcycles"),
    ("Ford Credit Floorplan Master Owner Trust A", "dealer inventory loans"),
    ("BANK 2019-BNK17", "other assets, mostly commercial mortgages"),
    ("Santander Drive Auto Receivables LLC", "companies that set up trusts"),
])
def test_what_is_left_out_has_a_reason(name, reason):
    assert ix.trust_of(name) is None
    assert ix.reason_out(name) == reason


def test_quarters_and_paths():
    q = ix.quarters(dt.date(2026, 12, 24))
    assert q[0] == (2016, 4) and q[1] == (2017, 1) and q[-1] == (2026, 4) and len(q) == 41
    assert ix.zip_path(1907570, "0001907570-22-000001") == (
        "edgar/data/1907570/000190757022000001/0001907570-22-000001.zip")


def test_a_trust_that_changes_its_name_is_flagged():
    changed = "\n".join([row("ABS-EE", "Exeter Automobile Receivables Trust 2022-1", 1, "2022-02-08", "0000000001-22-000001"),
                         row("ABS-EE", "Exeter Automobile Receivables Trust 2022-2", 1, "2022-05-08", "0000000001-22-000002")])
    _, deals, _, look = ix.sort_out(ix.parse(changed))
    assert deals[1].deal == "exeter-2022-1" and len(look) == 1
