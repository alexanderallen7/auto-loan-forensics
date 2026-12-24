"""One early and one late monthly report from each of the 26 lenders, trimmed to the lines that matter."""
import json
from pathlib import Path

import pytest

from alf.ingest import reports as R

SAMPLES = json.loads((Path(__file__).parent / "fixtures" / "reports.json").read_text(encoding="utf-8"))
by_name = lambda s: f"{s['lender']}-{s['when']}"


def read(sample):
    got = R.read(sample["lender"], "\n".join(sample["lines"]))
    return {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in got.items()}


@pytest.mark.parametrize("sample", SAMPLES, ids=by_name)
def test_every_lenders_report_reads_the_same_numbers(sample):
    assert read(sample) == sample["expected"]


@pytest.mark.parametrize("sample", SAMPLES, ids=by_name)
def test_charge_offs_less_recoveries_make_the_net_loss(sample):
    row = read(sample)
    if row["charged_off"] is None:
        assert sample["lender"] == "ally"                     # reports only the net figure
        return
    assert row["charged_off"] + (row["other_loss"] or 0) - row["recovered"] == pytest.approx(row["net_loss"], abs=0.5)


def test_every_lender_has_a_reader_and_a_sample():
    assert {s["lender"] for s in SAMPLES} == set(R.READERS) and len(SAMPLES) == 2 * len(R.READERS)


def test_a_line_is_found_by_its_label_and_not_its_number():
    sample = next(s for s in SAMPLES if by_name(s) == "exeter-late")
    moved = ["{9} | Some new line at the top | 123,456.78", *sample["lines"]]
    assert {k: v for k, v in read({**sample, "lines": moved}).items()} == sample["expected"]


@pytest.mark.parametrize("cell, value", [
    ("$(1,234.50)", -1234.5), ("(1,234.50) $", -1234.5), ("458,433.35 $", 458433.35), ("-", 0.0), ("2.39%", 2.39),
    ("1,250,109. 58", 1250109.58), ("n/a", None), ("Class A-1", None), ("", None)])
def test_numbers_as_lenders_type_them(cell, value):
    assert R.number(cell) == value


def test_a_date_with_a_typing_slip_still_reads():
    assert [d.isoformat() for d in R.dates("Collection Period Ending Date: | 06/30/20222")] == ["2022-06-30"]
    assert [d.isoformat() for d in R.dates("1 1/30/2026 and 2/1/22")] == ["2026-11-30", "2022-02-01"]
