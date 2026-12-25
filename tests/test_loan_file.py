"""The loan file reader against a slow, obvious one, and against the odd shapes that break fast ones."""
from __future__ import annotations

import random
from decimal import ROUND_HALF_UP, Decimal

import numpy as np
import pyarrow as pa
import pytest
from lxml import etree

from alf.ingest import absee
from alf.ingest.absee import FIELDS, MISSING

from made_up import loan_xml, record


def slow(xml: bytes) -> list[dict]:
    """The same fields read with an ordinary XML library and Decimal arithmetic."""
    rows = []
    for asset in etree.fromstring(xml):
        if not isinstance(asset.tag, str) or etree.QName(asset).localname != "assets":
            continue
        row = {}
        for el in asset:
            name = etree.QName(el).localname
            if name not in FIELDS or not (el.text or "").strip():
                continue
            column, kind = FIELDS[name]
            text = el.text.strip()
            if kind == "codes":
                row[column] = row.get(column, 0) | absee.BIT.get(int(text), 256)
                continue
            if column in row:
                continue
            if kind == "text":
                row[column] = text
            elif kind == "bool":
                row[column] = int(text.lower() in ("true", "1"))
            elif kind == "date":
                m, d, y = (int(p) for p in text.split("-"))
                row[column] = y * 10000 + m * 100 + d
            elif kind == "month":
                m, y = (int(p) for p in text.split("/"))
                row[column] = y * 12 + m - 1
            else:
                step = Decimal(1).scaleb(-absee.SCALE.get(kind, 0))
                row[column] = int((Decimal(text) / step).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        rows.append(row)
    return rows


def as_rows(batch) -> list[dict]:
    cols = {}
    for name, values in batch.columns.items():
        if name == "key":
            continue
        cols[name] = values.to_pylist() if isinstance(values, pa.Array) else [None if v == MISSING else int(v) for v in values]
    return [{k: v[i] for k, v in cols.items() if v[i] is not None} for i in range(batch.rows)]


def chop(xml: bytes, size: int):
    return (xml[i:i + size] for i in range(0, len(xml), size))


@pytest.mark.parametrize("prefix,pretty,size", [("", True, 1 << 20), ("", False, 977), ("ns2", True, 4096), ("al", False, 50)])
def test_matches_the_slow_reader(prefix, pretty, size):
    rng = random.Random(7)
    xml = loan_xml([record(i, rng) for i in range(40)], prefix, pretty)
    batch = absee.read(chop(xml, size))
    assert batch.rows == 40
    assert as_rows(batch) == slow(xml)
    assert batch.unread == {} and batch.repeated == {}


def test_missing_empty_and_charged_off_fields():
    rng = random.Random(3)
    xml = loan_xml([
        record(1, rng, obligorCreditScore=None, currentDelinquencyStatus="", chargedoffPrincipalAmount="8123.455",
               zeroBalanceCode="4", zeroBalanceEffectiveDate="09/2026", recoveredAmount="-12.5"),
        record(2, rng, assetNumber="A-2", vehicleModelName=None),
    ])
    batch = absee.read([xml])
    score, late, off = batch.columns["score"], batch.columns["days_late"], batch.columns["chargeoff"]
    assert score[0] == MISSING and score[1] != MISSING
    assert late[0] == MISSING                                  # an empty tag is missing, never zero
    assert off[0] == 812346 and off[1] == MISSING              # cents, a half rounds up
    assert batch.columns["recovery"][0] == -1250
    assert batch.columns["zero_month"][0] == 2026 * 12 + 8
    assert batch.columns["model"].to_pylist() == ["Model X&Y", None]
    assert batch.columns["asset"].to_pylist() == ["0009999999 - 000001", "A-2"]


def test_a_value_never_slides_into_the_next_loan():
    """The last field of one record is missing and the first of the next is present."""
    rng = random.Random(5)
    rows = [record(i, rng, repossessedIndicator=None if i % 2 else "true") for i in range(9)]
    batch = absee.read(chop(loan_xml(rows), 333))
    assert [v == MISSING for v in batch.columns["repossessed"]] == [i % 2 == 1 for i in range(9)]


def test_unreadable_values_are_counted_and_left_missing():
    rng = random.Random(1)
    xml = loan_xml([record(1, rng, obligorCreditScore="NONE", originalInterestRatePercentage="21.3%", originationDate="13/2025"),
                    record(2, rng)])
    batch = absee.read([xml])
    assert batch.unread == {"obligorCreditScore": 1, "originalInterestRatePercentage": 1, "originationDate": 1}
    assert batch.columns["score"][0] == MISSING and batch.columns["rate"][0] == MISSING


def test_a_loan_with_two_codes_keeps_both_whatever_their_order():
    rng = random.Random(1)
    batch = absee.read([loan_xml([record(1, rng, subvented=["1", "2"]), record(2, rng, subvented=["2", "1"]),
                                  record(3, rng), record(4, rng, subvented="98"), record(5, rng, subvented=None)])])
    assert batch.columns["subvented"].tolist() == [6, 6, 1, 64, MISSING]
    assert batch.repeated == {"subvented": 2}


def test_the_key_matches_a_loan_across_files():
    rng = random.Random(2)
    one = absee.read([loan_xml([record(i, rng) for i in range(30)])]).columns
    two = absee.read([loan_xml([record(i, rng) for i in reversed(range(30))])], fields=("assetNumber",)).columns
    assert len(set(one["key"].tolist())) == 30
    assert one["key"].tolist() == two["key"].tolist()[::-1]


@pytest.mark.parametrize("text,cents", [("0", 0), ("0.005", 1), ("0.004999", 0), ("-0.005", -1), ("1234567.891", 123456789),
                                        ("12.", 1200), (".5", 50), ("+3.1", 310), ("1.2E3", 120000), ("5e-1", 50)])
def test_money(text, cents):
    buf = np.frombuffer(text.encode(), np.uint8)
    out = np.empty(1, np.int64)
    assert absee._decimal(buf, np.array([0]), np.array([len(text)]), 2, out, MISSING) == 0
    assert out[0] == cents


def test_a_file_with_no_loans():
    assert absee.read([loan_xml([])]).rows == 0


def test_two_scores_in_one_field_give_the_fico():
    """Carvana's files from March 2026 on. Its earlier files and all its prospectuses use FICO."""
    given = ["VS 710, FICO 682", "FICO 634", "VS 582", "761", "", "VS 651,FICO 9x"]
    rows = [{**record(i, random.Random(i)), "obligorCreditScore": v} for i, v in enumerate(given)]
    batch = absee.scan(loan_xml(rows))
    assert batch.columns["score"].tolist() == [682, 634, MISSING, 761, MISSING, MISSING]
    assert batch.unread["obligorCreditScore"] == 1                                   # a loan with only the other score isn't an error
