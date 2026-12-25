"""The lenders' published loss assumptions, against passages read by eye: every lender that has one."""
import json
from pathlib import Path

import pytest

from alf.ingest import forecasts as F

CHECKED = json.loads((Path(__file__).parent / "fixtures" / "forecasts.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CHECKED, ids=lambda c: c["deal"])
def test_the_reader_agrees_with_the_hand_checked_list(case):
    got = F.find("\n".join(case["passage"]))
    assert (got.life, got.to_call, got.timing, len(got.curve)) == (case["life"], case["to_call"], case["timing"], case["months"])
    assert (got.curve[11], got.curve[23], got.curve[-1]) == pytest.approx((case["at_12"], case["at_24"], case["last"]))


def test_the_list_covers_every_lender_that_publishes_one():
    lenders = {c["deal"].rsplit("-20", 1)[0] for c in CHECKED}
    assert len(CHECKED) >= 40
    assert lenders == {"americredit", "bmw", "bridgecrest", "carmax", "carmax-select", "drive", "exeter", "ford", "gm-financial", "hyundai",
                       "mercedes-benz", "nissan", "porsche", "santander-drive", "volkswagen", "world-omni", "world-omni-select"}


@pytest.mark.parametrize("deal, life, to_call", [
    ("santander-drive-2022-1", 0.18, 0.1647), ("bridgecrest-2024-1", 0.275, 0.2671), ("carmax-2022-1", 0.022, None),
    ("gm-financial-2022-1", 0.012, None), ("world-omni-2022-a", 0.0148, None)])
def test_the_five_numbers_known_before_the_reader_was_written(deal, life, to_call):
    case = next(c for c in CHECKED if c["deal"] == deal)
    got = F.find("\n".join(case["passage"]))
    assert got.life == pytest.approx(life, abs=5e-5)
    assert got.to_call == (None if to_call is None else pytest.approx(to_call, abs=5e-5))


def test_a_curve_never_goes_down_and_ends_at_the_total():
    for case in CHECKED:
        got = F.find("\n".join(case["passage"]))
        rising = got.curve[:-3] if got.timing == "years of defaults" else got.curve          # the last recoveries come after the last defaults
        assert all(b >= a - 1e-9 for a, b in zip(rising, rising[1:])), case["deal"]
        ends = [x for x in (got.life, got.to_call) if x]          # some tables run to the call, others to the last loan
        assert min(abs(got.curve[-1] / x - 1) for x in ends) < 0.012, case["deal"]


def test_a_timetable_of_defaults_is_turned_into_net_losses():
    """CarMax says when loans default, and that half of each comes back three months later. Early on its net loss runs ahead of the timetable."""
    lines = ["an assumed cumulative net loss rate as a percentage of the Pool Balance as of the Cutoff Date of 2.00%;",
             "a default timing curve that assumes that 50% of defaults occur in the first year after the Closing Date and 50% of defaults occur in the second year after the Closing Date;",
             "a recovery rate on defaulted Receivables of 50% of the outstanding principal balance thereof, with a lag time between default and recovery of three months;"]
    got = F.find("\n".join(lines))
    share = lambda month: got.curve[month - 1] / 0.02
    assert [share(m) for m in (3, 12, 24, 27)] == pytest.approx([0.25, 0.625, 1.125, 1.0]) and len(got.curve) == 27         # by month 3 nothing has come back yet
    assert max(got.curve) == got.curve[23] and got.life == 0.02
    as_losses = F.find("\n".join([lines[0], lines[1].replace("default", "loss").replace("losss", "losses"), lines[2]]))                   # its first prospectus timed losses
    assert as_losses.timing == "years" and as_losses.curve[11] == pytest.approx(0.01)
    no_recoveries = F.find("\n".join(lines[:2]))                                      # Nissan gives no recovery rate, so its timetable is used as it stands
    assert no_recoveries.timing == "years" and no_recoveries.curve[11] == pytest.approx(0.01)


def test_no_number_is_made_up_where_the_lender_gives_none():
    assert F.find("The sponsor will retain an eligible vertical interest equal to 5% of each class of notes.\nLosses may exceed 3.00%.") is None
    assert F.keeps("will retain an eligible vertical interest") == "slice of every class"
    assert F.keeps("the certificates are an eligible horizontal residual interest") == "bottom slice"


def test_a_table_with_a_missing_month_is_refused():
    lines = ["cumulative net losses on the receivables, as a percentage of the initial pool balance, occur each month at the following rates:",
             "1 | 0.10% | 3 | 0.30%", "2 | 0.20% | 5 | 0.50%"]
    with pytest.raises(ValueError, match="skips"):
        F.find("\n".join(lines))


def test_page_numbers_inside_a_table_do_not_end_it():
    lines = ["cumulative net losses on the receivables, as a percentage of the initial pool balance, occur each month at the following rates:",
             "1 | 0.10% | 3 | 0.30%", "57", "Table of Contents", "2 | 0.20% | 4 | 0.50%"]
    assert F.find("\n".join(lines)).curve == [0.001, 0.002, 0.003, 0.005]
