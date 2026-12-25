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


def test_every_report_says_what_came_in():
    """Three programs print only the total of everything collected. The others print the interest."""
    kinds = {s["lender"]: {k for k in ("interest", "collected") if read(s)[k]} for s in SAMPLES}
    assert {k for k, v in kinds.items() if v == {"collected"}} == {"ally", "world-omni", "world-omni-select"}
    assert all(len(v) == 1 for v in kinds.values())


def test_every_report_but_allys_says_how_much_principal_was_paid():
    assert {s["lender"] for s in SAMPLES if not read(s)["principal"]} == {"ally"}


def test_principal_paid_adds_up_payments_and_payoffs_where_a_report_keeps_them_apart():
    assert R.read("ford", "Principal Collections | 100.25\nPrepayments in Full | 50.50\nLiquidation Proceeds | 7.00")["principal"] == 150.75
    assert R.read("gm-financial", "{2} | Collections on Receivables outstanding at end of period | {2} | 80\n{3} | Collections on Receivables paid off during period | {3} | 20")["principal"] == 100.0
    assert R.read("honda", "Principal Collections | 100.25\nPrepayments in Full | 50.50\nTotal Principal Collections | 171.00")["principal"] == 150.75        # the total holds bought-back loans too


def test_interest_is_read_past_an_empty_column_and_without_its_sign():
    assert R.read("exeter", "{3} | Less amounts allocable to interest and fees | {3} | 0.00 | -$5,017.97")["interest"] == 5_017.97
    assert R.read("exeter", "{3} | Less amounts allocable to interest and fees | {3} | 0.00")["interest"] == 0.0


def test_what_came_in_does_not_help_pick_the_report_out_of_a_filing():
    assert R.found(R.read("ford", "Interest Collections | 3,453,404.92")) == 0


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


def test_a_comma_typed_as_a_point():
    assert R.number("1.067,394,391.04") == 1_067_394_391.04 and R.number("1.23.4") is None


def test_a_report_made_of_pictures_is_read_past_the_note_table():
    """The words behind the picture run together on one line. The note rows carry their number once."""
    items = [f"({n}) Item number {n} (e) ({n}) {n}00.00" for n in range(1, 23)]
    items += [f"({n}) Class {c} 185,400,000.00 21,070,906.56 69.50%" for n, c in zip(range(23, 29), "ABCDEF")]
    items += [f"({n}) Filler words that make the line long enough to be a picture ({n}) {n}00.00" for n in range(29, 45)]
    items += ["(45) Net Charged\u2010Off Receivables losses occurring in current Collection Period {(38)-(41)} (45) 1,044,536.91",
              "(46) The aggregate amount of Net Charged\u2010Off Receivables losses as of the last day of the current Collection Period (46) 43,308,553.95"]
    got = R.read("carvana", "CRVNA Servicer Report Collection Period: 8/1/2024 Through 8/31/2024 " + " ".join(items))
    assert (got["net_loss"], got["cum_net_loss"]) == (1_044_536.91, 43_308_553.95)


def test_an_empty_line_of_defaults_means_none_yet():
    lines = ["{96} Receivables becoming Defaulted Receivables during period | {96} |  | ", "{98} Net Liquidation Proceeds collected during period | {98} | 54 | (13,590.46)"]
    got = R.read("santander-drive", "\n".join(lines))
    assert got["charged_off"] == 0.0 and got["recovered"] == -13590.46 and got["net_loss"] is None


def test_ally_counts_what_borrowers_owe_and_not_a_discounted_balance():
    lines = ["Aggregate Receivables Principal Balance | 1,071,953,466.28 | 1,071,953,466.28 | 997,814,017.06", "Aggregate Amount Financed | 1,112,887,614.32 | 1,112,887,614.32 | 1,034,681,113.36",
             "Average Aggregate Amount Financed | Number of Units Charged-Off | Net Charge-Offs"]
    got = R.read("ally", "\n".join(lines))
    assert (got["pool_original"], got["pool_start"], got["pool_end"]) == (1_112_887_614.32, 1_112_887_614.32, 1_034_681_113.36)


def test_fords_report_on_two_months_ends_with_the_second():
    table = lambda month, count, close: [f"Pool Information - {month}", f"Number of Receivables Outstanding | 34,181 | {count}", f"Pool Balance | 914,193,806.49 | {close}"]
    losses = lambda head, off, late: [head, f"Realized Loss (Charge-Offs) | 35 | {off}", "(Recoveries) | 0 | 0.00", f"Net Loss for Current Collection Period | {off}", f"31-60 Days Delinquent | 0.33% | 115 | {late}"]
    lines = [*table("April", "33,507", "882,711,301.76"), *table("May", "32,728", "855,078,182.47"), *losses("VIII. NET LOSS AND DELINQUENT RECEIVABLES - APRIL", "111.78", "2,933,301.87"),
             *losses("NET LOSS AND DELINQUENT RECEIVABLES - MAY", "155.91", "2,840,354.39")]
    got = R.read("ford", "\n".join(lines))
    assert (got["pool_start"], got["pool_end"], got["loans_end"], got["late_31"]) == (914_193_806.49, 855_078_182.47, 32_728.0, 2_840_354.39)
    assert got["charged_off"] == got["net_loss"] == pytest.approx(267.69)


def test_a_date_with_a_typing_slip_still_reads():
    assert [d.isoformat() for d in R.dates("Collection Period Ending Date: | 06/30/20222")] == ["2022-06-30"]
    assert [d.isoformat() for d in R.dates("1 1/30/2026 and 2/1/22")] == ["2026-11-30", "2022-02-01"]


@pytest.mark.parametrize("lines, start, rate", [
    (["    {57} Base Servicing Fee | {57} | 1,424,146"], 759_544_286, 0.0225),                                                                  # AmeriCredit
    (["1A | Servicing Fee | 3.50% | $1,577,852.58 | $0.00 | -2.8%", "Supplemental Servicing Fees | $40,806.21"], 540_978_025.94, 0.035),      # Bridgecrest
    (["1 | Serv. Strip Amount to Pay Servicing Fee (Excess Distributed to Class XS Notes) | 1.00% | 236,062.31 | 0.00 | -3.5%"], 283_274_774.29, 0.01),   # Carvana
    (["Servicing Fee", "Calculated Fee | Carryover Shortfall | Change from prior period | Total", "2,852,142.57 | 0.00 | 0.00 | 2,852,142.57"], 1_140_857_028.8, 0.03),   # Santander
    (["Servicing Fee (1) | (549,692.37)"], 527_704_673.48, 0.0125),                                                                           # World Omni Select
    (["Backup Servicing Fees | {45} | $3,500.00", "Unpaid Servicing Fee | 1,315,791.42"], 526_316_569.91, None),
    (["Servicing Fee | 1,010,000.00"], 500_000_000, None)])                                                                                   # not a round rate
def test_the_servicing_fee_is_found_by_its_size(lines, start, rate):
    assert R.fee_rate("\n".join(lines), start) == rate and R.fee_rate("\n".join(lines), None) is None
