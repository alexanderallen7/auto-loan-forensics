"""Reading bond classes out of a monthly report. The layouts are the lenders'; every number is made up."""
from __future__ import annotations

import pytest

from alf.ingest import bonds as B

money = lambda x: f"{x:,.2f}"


def interest(balance: float, rate: float, days: int) -> str:
    return money(balance * rate * days / 360)


SOLD = {"A-1": 50e6, "A-2": 120e6, "A-3": 80e6, "B": 30e6, "C": 20e6}
RATE = {"A-1": 0.0212345, "A-2": 0.0310, "A-3": 0.0345, "B": 0.0410, "C": 0.0525}
DAYS = {"A-1": 28, "A-2": 30, "A-3": 30, "B": 30, "C": 30}


def across() -> list[str]:
    rows = [" | ".join([*(f"Class {c}" for c in SOLD), "Total"]), "{10} Original Note Balance | {10} | " + " | ".join(money(v) for v in [*SOLD.values(), sum(SOLD.values())])]
    return rows + [f"{{{36 + i}}} | Class {c} | {money(b)} | {RATE[c]:.5%} | {DAYS[c]} | {interest(b, round(RATE[c], 7), DAYS[c])}" for i, (c, b) in enumerate(SOLD.items())]


def stacked() -> list[str]:
    out = []
    for c, b in SOLD.items():
        out += [f"Class {c}", f"Original Note Balance | {money(b)}", f"Coupon | {RATE[c]:.5%}", f"Interest paid | {interest(b, round(RATE[c], 7), DAYS[c])}"]
    return out + [f"Total notes | {money(sum(SOLD.values()))}"]


def said() -> list[str]:
    rows = [f"Original Class {c} Note Balance | {money(b)}" for c, b in SOLD.items()] + [f"Original Note Balance | {money(sum(SOLD.values()))}"]
    return rows + [f"Class {c} | {money(b)} | {RATE[c]:.5%} | {interest(b, round(RATE[c], 7), DAYS[c])}" for c, b in SOLD.items()]


@pytest.mark.parametrize("layout", [across, stacked, said])
def test_each_layout_gives_the_same_classes(layout):
    rows = layout()
    balance, why = B.balances(rows, 330e6)
    assert balance == SOLD and why == ""
    rate, floating = B.rates(rows, balance)
    assert rate == pytest.approx(RATE, abs=1e-7) and not floating


def test_a_reading_has_to_pass_every_test():
    rows = across()
    assert B.balances(rows, 1000e6)[1] == "30% of the pool"
    assert B.balances(rows, 250e6)[1] == "120% of the pool"
    assert B.balances(["Class A-1 | 50,000,000.00", "Class A-3 | 80,000,000.00", "Total | 130,000,000.00"], 140e6)[1] == "classes found: A-1, A-3"
    assert B.balances(["Class A-1 | 50,000,000.00", "Class B | 30,000,000.00"], 90e6)[1] == "the sum 80,000,000 is not printed"


def test_a_rate_has_to_give_the_interest_that_was_paid():
    """A trigger level sits beside the class before its rate does, and the days in the month can look like one."""
    b = 120e6
    rows = [f"Class B | {money(b)} | 5.00% | 4.10000% | {interest(b, 0.041, 30)}"]
    assert B.rates(rows, {"B": b})[0] == pytest.approx({"B": 0.041})
    assert B.unearned("\n".join(rows), {"B": b}, {"B": 0.05}) == ["B"]


def test_a_floating_class_takes_its_twins_rate():
    classes = ["A-1", "A-2a", "A-2b", "A-3", "B"]
    assert B.fill({"A-1": 0.02, "A-2a": 0.031, "A-3": 0.034, "B": 0.04}, {"A-2b"}, classes)["A-2b"] == 0.031
    assert B.fill({"A-1": 0.02, "A-2a": 0.031, "A-2b": 0.029, "A-3": 0.034, "B": 0.04}, set(), classes)["A-2b"] == 0.031


def test_rates_worked_out_from_the_second_months_interest():
    """A report with no rates in it. Class C was kept by the lender and earns nothing."""
    first = [f"Class A-1 Interest | {interest(50e6, 0.02, 25)}"]
    second = [f"a. Class A-1 Monthly Interest | {interest(40e6, 0.02, 31)}", f"b. Class A-2 Monthly Interest | {money(120e6 * 0.03 / 12)}", "c. Class B Monthly Interest | 0.00"]
    got = B.from_interest(second, {"A-1": 40e6, "A-2": 120e6, "B": 30e6}, 31, first, SOLD)
    assert got == pytest.approx({"A-1": 0.02, "A-2": 0.03, "B": 0.0}, abs=1e-6)


def test_labels_are_read_the_same_way_however_they_are_written():
    assert [B.name(x) for x in ("A-2a", "a - 2 - A", "A2b", "b")] == ["A-2a", "A-2a", "A-2b", "B"]
    # A list marked e. and f. holds no classes E and F, and a lone letter needs the word class or its own cell.
    rows = ["e. Servicing fee | 1,250,000.00", "B other amounts | 2,000,000.00", "Class B | 3,000,000.00", "C | 4,000,000.00"]
    assert B.in_rows(rows) == {"B": 3_000_000.0, "C": 4_000_000.0}


@pytest.mark.parametrize("rows", [
    ["{94} Specified Reserve Balance | 3,300,000.00", "{95} Beginning of period Reserve Account balance | 3,300,000.00", "Deposit to the Reserve Account | 1,900,000.00", "Class N Reserve Account Balance | 990,000.00"],
    ["Reserve Account | 3,300,000.00 | 3,300,000.00 | 3,300,000.00"],
    ["Required Reserve Amount | 3,300,000.00"],
    ["VI. RESERVE ACCOUNT", "Beginning Period Amount | 3,300,000.00", "Ending Period Amount | 3,300,000.00"],
    ["As required under Regulation RR the fair value is $16,000,000 and the reserve account " + "x" * 400 + " (77) Beginning of Period Reserve Account Balance (77) 3,300,000.00 (80) Ending Reserve Account Balance (80) 3,300,000.00"],
], ids=["printed often", "one line", "called required", "under a heading", "all in one line"])
def test_the_reserve_account_is_the_amount_its_lines_agree_on(rows):
    assert B.reserve(rows, 330e6) == 3_300_000.0
    assert B.reserve(rows, 30e6) is None                                       # more than 5% of the pool is something else


def test_an_amount_seen_once_is_not_taken_for_the_reserve():
    assert B.reserve(["Reserve Account Deposit | 3,300,000.00"], 330e6) is None


def test_the_word_class_can_run_into_the_name():
    """Three Mercedes-Benz reports print "ClassA-1 Notes"."""
    rows = [f"Class{c} Notes | {money(b)} | {money(b)}" for c, b in SOLD.items()] + [f"Total Note Balance | {money(sum(SOLD.values()))}"]
    assert B.balances(rows, 330e6) == (SOLD, "")
    assert B.in_rows(["Classes | 3,000,000.00", "Classic | 4,000,000.00"]) == {}


def test_a_deal_can_have_one_class_a():
    """Carvana 2021-N1 sold a Class A with no number. Where the A classes have numbers, "Class A" is their total."""
    sold = {"A": 180e6, "B": 50e6, "C": 70e6}
    rows = [f"({24 + i}) | Class {c} | {money(b)} | {money(b)}" for i, (c, b) in enumerate(sold.items())] + [f"Total | {money(300e6)}"]
    assert B.balances(rows, 330e6) == (sold, "")
    both = said() + [f"Class A | {money(250e6)}"]
    assert B.balances(both, 330e6) == (SOLD, "")
    assert B.balances([f"Class A | {money(250e6)}", *across()], 330e6) == (SOLD, "")


def test_a_note_factor_counts_to_the_decimals_it_is_printed_with():
    """Nissan prints two decimals from late 2025 on, and its total takes in the certificates."""
    ends = {"A-1": 44e6, "A-2": 120e6, "B": 30e6}
    row = lambda c, factor: f"Class {c} Notes | {money(SOLD[c])} | {money(SOLD[c])} | {money(ends[c])} | {factor}"
    good = [row("A-1", "0.88"), row("A-2", "1.00"), row("B", "1.00")]
    wrong = [row("A-1", "0.87"), *good[1:]]
    assert B.balances(good, 210e6) == ({c: SOLD[c] for c in ends}, "")
    assert B.balances(wrong, 210e6)[1] == "the sum 200,000,000 is not printed"


def test_a_class_the_lender_kept_earns_no_interest():
    """Toyota 2022-B leaves the rate out for its A-1 and says its interest was nothing."""
    rows = ["A-1 | $0.00 | $0.00 | $0.00 | $0.00 | $12,000,000.00", f"A-2 | 3.10000% | ${interest(120e6, 0.031, 30)}", "Interest - Class A-1 Notes | $0.00 | $0.00 | $0.00", f"Interest - Class A-2 Notes | ${interest(120e6, 0.031, 30)} | $0.00"]
    assert B.rates(rows, {"A-1": 50e6, "A-2": 120e6})[0] == pytest.approx({"A-1": 0.0, "A-2": 0.031})


def test_a_report_with_no_month_on_it_gets_the_month_before_it_was_filed():
    """The first report of Toyota 2026-D doesn't say which month it covers."""
    import datetime as dt
    import pandas as pd
    got = B.dated(pd.DataFrame({"filed": [dt.date(2026, 11, 24), dt.date(2026, 12, 22), dt.date(2026, 1, 15)], "period": [None, dt.date(2026, 11, 30), None]}))
    assert list(got) == [dt.date(2026, 10, 31), dt.date(2026, 11, 30), dt.date(2025, 12, 31)]
