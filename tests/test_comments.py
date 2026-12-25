"""Exhibit 103, where a lender says what its loan file's columns mean."""
from __future__ import annotations

import datetime as dt

import made_up as M
import pandas as pd
import pytest
from alf.ingest import comments as C
from alf.sec import zipread as Z

AS_NOTES = b"""<?xml version="1.0" encoding="utf-8"?>
<assetData>
  <assets>
    <!--General Comments - Exhibit 103

        Asset Related Document -->
    <originalLoanTerm />
    <!--  Item 3(c)(4)  Original Loan Term - A partial calendar
          month is counted as one month. -->
    <obligorCreditScore />
  </assets>
</assetData>"""
AS_FIELDS = b"""<comments>
<commentData><commentNumber>Item 3(i)(2)</commentNumber><commentColumn>Amounts Recovered</commentColumn><commentDescription>Net of sale costs &amp; fees.</commentDescription></commentData>
<commentData><commentNumber></commentNumber><commentColumn></commentColumn><commentDescription>None</commentDescription></commentData>
</comments>"""


def test_comments_written_as_xml_notes_are_read_in_order():
    assert C.read(AS_NOTES) == ["General Comments - Exhibit 103 Asset Related Document", "Item 3(c)(4) Original Loan Term - A partial calendar month is counted as one month."]


def test_comments_written_as_fields_are_read_one_line_to_an_item():
    assert C.read(AS_FIELDS) == ["Item 3(i)(2) | Amounts Recovered | Net of sale costs & fees.", "None"]


def test_a_file_that_is_not_well_formed_still_gives_its_text():
    assert C.read(b"<assetData><!-- Item 3(a) Kept --><b>Loans & leases</b>") == ["Item 3(a) Kept", "Loans & leases"]


def test_the_comment_file_is_the_small_xml_and_not_the_loan_file():
    body = M.zipped({"loans.xml": b"<assetData>" + b"x" * 50_000 + b"</assetData>", "ex103.xml": AS_NOTES, "filing.txt": b"y" * 50_000})
    assert [e.name for e in C.pick(Z.list_entries(body, len(body)))] == ["ex103.xml"]
    alone = M.zipped({"loans.xml": b"<assetData/>" * 9})
    assert C.pick(Z.list_entries(alone, len(alone))) == []


def test_the_newest_filing_made_by_the_sale_is_read():
    filings = pd.DataFrame({"deal": "a", "cik": 1, "form": ["ABS-EE", "ABS-EE", "ABS-EE", "10-D"], "accession": ["1", "2", "3", "4"],
                            "filed": [dt.date(2022, 1, 5), dt.date(2022, 1, 20), dt.date(2022, 3, 15), dt.date(2022, 1, 21)]})
    assert C.launch(filings, {"a": dt.date(2022, 1, 25)}).accession.tolist() == ["2"]
    assert C.launch(filings, {"a": dt.date(2022, 1, 2)}).accession.tolist() == ["1"]              # nothing was public yet, so the first
