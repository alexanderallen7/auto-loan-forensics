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


# Honda's yield supplement account --------------------------------------------------------------------

def account(begins: float, paid_in: float, ends: float, back: float = 0.0) -> str:
    """The lines Honda prints about it. In a deal's last month the whole balance goes in and most of it goes back."""
    return "\n".join([f"Yield Supplement Account Deposit | {money(900.0)}", f"Yield Supplement Deposit | {money(paid_in + back)}", "Reconciliation of Reserve Account | Reconciliation of Yield Supplement Account",
                      f"Beginning Reserve Account Balance | {money(50.0)} | Beginning Yield Supplement Account Balance | {money(begins)}",
                      f"Release of Reserve to Seller | 0.00 | Release of Yield Supplement Account Balance to Seller | {money(back)}",
                      f"Ending Reserve Account Balance | {money(50.0)} | Ending Yield Supplement Account Balance | {money(ends)}"])


def test_the_supplement_account_is_followed_by_its_own_balance():
    """Honda 2019-1 dated two reports October 2019, and another deal's report was filed under Honda 2023-2."""
    right = [account(900.0, 300.0, 605.0), account(605.0, 200.0, 409.0), account(409.0, 150.0, 260.0), account(260.0, 100.0, 0.0, back=161.0)]
    assert B.supplement(right) == [300.0, 200.0, 150.0, 100.0]
    assert B.supplement([right[2], right[0], account(777.0, 50.0, 730.0), right[1], right[1], right[3]]) == [300.0, 200.0, 150.0, 100.0]
    assert B.supplement(right[:2]) == [300.0, 200.0]                              # a deal still running


def test_a_deal_without_a_supplement_account_has_none():
    assert B.supplement(["Yield Supplement Overcollateralization Amount | 12,000,000.00", "Reserve account | 50.00"]) == []


# What is still owed in a later month ---------------------------------------------------------------

LEFT = 31_250_000.25                                   # of A-3, with A-1 and A-2 gone and B and C untouched
OWED = LEFT + SOLD["B"] + SOLD["C"]


def by_line() -> list[str]:
    return ["{10} Original Note Balance | {10} | 50,000,000.00 | 300,000,000.00", f"{{11}} Beginning of period Note Balance | {{11}} | | | 40,000,000.00 | 90,000,000.00", f"{{19}} End of period Note Balance | {{19}} | | | {money(LEFT)} | {money(OWED)}"]


def in_two_lines() -> list[str]:
    """AmeriCredit and GM Financial break the line after the first classes, and round to dollars."""
    return [f"{{16}} | End of period Note Balance | {{16}} | 0 | 0 | {LEFT:,.0f}", f"{{23}} | End of period Note Balance | {{23}} | 30,000,000 | 20,000,000 | {OWED:,.0f}"]


def dated_lines() -> list[str]:
    """World Omni: the total first, then each class."""
    return ["Note Balance @ 01/17/23 | 90,000,000.00", f"Note Balance @ 02/15/23 | {money(OWED)}", "Note Balance @ 01/17/23 | 40,000,000.00", f"Note Balance @ 02/15/23 | {money(LEFT)}", "Note Balance @ 01/17/23 | 30,000,000.00", "Note Balance @ 02/15/23 | 30,000,000.00"]


def after_all() -> list[str]:
    """Carvana's deals of 2021 that pay every class at once."""
    return ["Original Aggregate Note Balance | (23) | 300,000,000.00", f"(31) | Aggregate Note Balance after all distributions {{sum of (24:29)}} | (31) | {money(OWED)}"]


def after_all_in_one_line() -> list[str]:
    return [f"(32) 5,750,000.00 (33) Aggregate Note Balance after all distributions {{sum of (25:30)}} (33) {money(OWED)} (34) Specified Reserve Amount (34) 5,750,000.00"]


def with_interest_between() -> list[str]:
    """Ally: sold, began with, principal, interest, both, left. Its next table is about interest alone."""
    return ["A-2 | 02007NAB4 | 120,000,000.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00", f"A-3 | 02007NAC2 | 80,000,000.00 | 40,000,000.00 | 8,749,999.75 | 115,000.00 | 8,864,999.75 | {money(LEFT)}",
            "B | 02007NAE8 | 30,000,000.00 | 30,000,000.00 | 0.00 | 102,500.00 | 102,500.00 | 30,000,000.00", "C | 02007NAF5 | 20,000,000.00 | 20,000,000.00 | 0.00 | 87,500.00 | 87,500.00 | 20,000,000.00",
            "A-2 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00", "A-3 | 0.00 | 115,000.00 | 0.00 | 115,000.00 | 0.00"]


def with_a_share() -> list[str]:
    """Fifth Third: the share of the class still owed, then what it began with, was paid and has left."""
    return [f"Class A-3 Notes | 39.1% | $40,000,000.00 | $8,749,999.75 | ${money(LEFT)}", "Class B Notes | 100.0% | $30,000,000.00 | $0.00 | $30,000,000.00", "Class C Notes | 100.0% | $20,000,000.00 | $0.00 | $20,000,000.00"]


def summed() -> list[str]:
    return [f"d. Class A-3 Note Balance | 40,000,000.00 | {money(LEFT)}", f"i. Note Balance (sum a - h) | 90,000,000.00 | {money(OWED)}"]


def with_factors() -> list[str]:
    return [f"Class A-3 Notes | 40,000,000.00 | 0.5000000 | {money(LEFT)} | {LEFT / SOLD['A-3']:.7f} | 8,749,999.75", "Class B Notes | 30,000,000.00 | 1.0000000 | 30,000,000.00 | 1.0000000 | -", "Class C Notes | 20,000,000.00 | 1.0000000 | 20,000,000.00 | 1.0000000 | -"]


def after_payment() -> list[str]:
    """Carvana. The words come after the class."""
    return [f"(32) | Class A-3 Note Balance after Class A-3 Monthly Principal Payment | (32) | {money(LEFT)}", "(44) | Class B Note Balance after Class B Monthly Principal Payment | (44) | 30,000,000.00", "(50) | Class C Note Balance after Class C Monthly Principal Payment | (50) | 20,000,000.00"]


def before_less_paid() -> list[str]:
    return [f"Class A-2 Notes | 120,000,000.00 | - | - | -", f"Class A-3 Notes | 80,000,000.00 | 40,000,000.00 | 8,749,999.75 | {money(LEFT)}", "Class B Notes | 30,000,000.00 | 30,000,000.00 | - | 30,000,000.00", "Class C Notes | 20,000,000.00 | 20,000,000.00 | - | 20,000,000.00"]


def one_long_line() -> list[str]:
    """Carvana from 2023 on."""
    return ["Collections 1.00 " + " ".join(f"({i}) Class {c} Note Balance after Class {c} Monthly Principal Payment ({i}) {money(x)} ({i + 1}) Class {c} Pool Factor ({i + 1}) 39.06%"
                                           for i, c, x in ((26, "A-2", 0.0), (32, "A-3", LEFT), (44, "B", SOLD["B"]), (50, "C", SOLD["C"])))]


def with_a_rate_per_thousand() -> list[str]:
    """BMW. What each bond got follows the balances, and reads like one more of them."""
    return [f"Class A-3 Notes | 40,000,000.00 | 8,749,999.75 | {money(LEFT)} | 56.78 | 0.68", "Class B Notes | 30,000,000.00 | - | 30,000,000.00 | 0.00 | 1.00", "Class C Notes | 20,000,000.00 | - | 20,000,000.00 | 0.00 | 1.00"]


@pytest.mark.parametrize("layout", [by_line, in_two_lines, dated_lines, after_all, after_all_in_one_line, with_interest_between, with_a_share, summed, with_factors, after_payment, before_less_paid, one_long_line, with_a_rate_per_thousand])
def test_each_layout_tells_what_the_bonds_are_still_owed(layout):
    assert B.still_owed(layout(), SOLD) == pytest.approx(OWED, abs=1)


def test_the_two_halves_of_a_class_are_paid_side_by_side():
    sold = {"A-1": 50e6, "A-2a": 80e6, "A-2b": 40e6, "A-3": 60e6}
    rows = ["Class A-2-A Notes | 80,000,000.00 | 20,000,000.00 | 5,000,000.00 | 15,000,000.00 | 0.1875000", "Class A-2-B Notes | 40,000,000.00 | 10,000,000.00 | 2,500,000.00 | 7,500,000.00 | 0.1875000",
            "Class A-3 Notes | 60,000,000.00 | 60,000,000.00 | - | 60,000,000.00 | 1.0000000"]
    assert B.still_owed(rows, sold) == pytest.approx(82.5e6)
    assert B.still_owed([rows[0], rows[2]], sold) is None                                                                   # one half was not read


def test_what_is_owed_has_to_fit_a_deal_that_pays_from_the_top():
    assert B.still_owed([f"i. Note Balance (sum a - h) | 1.00 | {money(sum(SOLD.values()) + 5)}"], SOLD) is None             # more than was sold
    assert B.still_owed([with_factors()[0], with_factors()[2]], SOLD) is None                                               # B is missing below a class still being paid
    assert B.still_owed([f"Class A-3 Notes | 40,000,000.00 | 8,749,999.75 | {money(LEFT)}", "Class B Notes | 21,000,000.00 | 1,000,000.00 | 20,000,000.00", with_factors()[2]], SOLD) is None      # B paid ahead of its turn
    assert B.still_owed(["Class A-1 | 1.20%"], SOLD) is None
    assert B.still_owed([with_factors()[2]], SOLD) is None                                                                  # C owes everything, and nothing says the rest are gone
    assert B.still_owed([f"Class {c} Notes | {money(SOLD[c])} | 0.00 | 0.00 | 0.00 | 0.0000000" for c in ("A-1", "A-2", "A-3", "B")] + [with_factors()[2]], SOLD) == SOLD["C"]
    assert B.still_owed(["Class C Notes | 2.33% | $17,125.50 | $- | $17,125.50"], SOLD) is None                             # interest, laid out like a balance



# Cash the lender paid in ---------------------------------------------------------------------------

def cash_note(amount: str, day: str) -> str:
    return (f"{{72}} | Reserve Account deposit from EFCAR, LLC | {{72}} | ${amount}.00\nA capital contribution of ${amount} was made by EFCAR, LLC to Exeter Automobile Receivables Trust 2022-2 on {day} "
            "by deposit of such amount into the Reserve Account in accordance with the Capital Contribution Agreement among Exeter Finance LLC,\nEFCAR, LLC, as reflected on line 72 of this certificate.")


FEE_NOTE = ("For administrative convenience, the reported Base Servicing Fee has been reduced by the amount of a capital contribution being made by EFCAR, LLC to Exeter Automobile Receivables Trust 2022-2 on the "
            "Distribution Date, in accordance with the terms of a\nCapital Contribution Agreement. If no such capital contribution were made on the Distribution Date, the reported Base Servicing Fee would have been $1,496.")


def reports(*rows: tuple):
    import datetime as dt
    import pandas as pd
    day = dt.date.fromisoformat
    return pd.DataFrame([{"period": day(p), "filed": day(f), "accession": a, "text": t} for p, f, a, t in rows])


def test_cash_a_lender_paid_in_counts_once_in_the_first_month_that_reports_it():
    """Exeter's April 2023 reports print March's note again, and a report can be split into several documents."""
    import datetime as dt
    t = reports(("2023-04-30", "2023-05-26", "c", cash_note("5,500,000", "March 30, 2023")), ("2023-03-31", "2023-04-28", "b", "Page 1"), ("2023-03-31", "2023-04-28", "b", cash_note("5,500,000", "March 30, 2023")),
                ("2025-07-31", "2025-08-26", "d", cash_note("6,000,000", "August 13, 2025")))
    got = B.contributions(t)
    assert [(g["period"], g["amount"], g["paid_on"], g["accession"], g["what"]) for g in got] == [(2023 * 12 + 2, 5_500_000.0, dt.date(2023, 3, 30), "b", "cash"), (2025 * 12 + 6, 6_000_000.0, dt.date(2025, 8, 13), "d", "cash")]


def test_a_fee_the_lender_gave_up_is_the_months_own():
    """Both of Exeter's reports print January's fee, so the amount is worked out from the balance and not read."""
    got = B.contributions(reports(("2023-01-31", "2023-02-28", "a", FEE_NOTE), ("2023-02-28", "2023-03-28", "b", FEE_NOTE)))
    assert [(g["period"], g["what"], g["amount"], g["paid_on"]) for g in got] == [(2023 * 12, "fee", None, None), (2023 * 12 + 1, "fee", None, None)]


def test_other_mentions_of_contributions_are_not_cash():
    assert B.contributions(reports(("2023-01-31", "2023-02-28", "a", "receivables purchased pursuant to Receivables Contribution Agreement | (6) | 1 | $9,634.70"))) == []


def test_what_is_owed_month_by_month_takes_the_last_filing_that_can_be_read():
    text = "\n".join
    t = reports(("2022-01-31", "2022-02-20", "a", text(by_line())), ("2022-02-28", "2022-03-20", "b", "a page with no balances"), ("2022-01-31", "2022-02-25", "c", text(by_line()).replace(money(OWED), money(OWED - 100))),
                ("2022-01-31", "2022-02-26", "d", "a correction that shows only the loans"))
    assert B.owed_by_month(t, SOLD, first=2022 * 12) == {1: OWED - 100}


def test_everything_paid_in_is_stored_by_month(tmp_path, monkeypatch):
    import pandas as pd
    monkeypatch.setattr(B.D, "REPORTS", tmp_path), monkeypatch.setattr(B, "one", lambda deal, pool: ([{"deal": deal, "class": c, "rank": i + 1, "original": v} for i, (c, v) in enumerate(SOLD.items())], ""))
    monkeypatch.setattr(B, "DEAL_MONTHS", tmp_path / "months"), (tmp_path / "months").mkdir()
    pd.DataFrame({"period": [2023 * 12, 2023 * 12 + 1], "pool_start": [120e6, 110e6]}).to_parquet(tmp_path / "months" / "e.parquet")
    reports(("2023-01-31", "2023-02-28", "a", FEE_NOTE), ("2023-02-28", "2023-03-28", "b", FEE_NOTE + "\n" + cash_note("2,000,000", "March 13, 2023"))).to_parquet(tmp_path / "e.parquet")
    reports(("2023-01-31", "2023-02-28", "x", account(900.0, 300.0, 605.0) + "\n" + "\n".join(by_line())), ("2023-02-28", "2023-03-28", "y", account(605.0, 200.0, 409.0))).to_parquet(tmp_path / "h.parquet")
    deals = pd.DataFrame({"deal": ["e", "h"], "pool": [320e6, 320e6], "first_period": [2023 * 12, 2023 * 12], "servicing_fee": [0.03, 0.01]})
    B.build(deals, tmp_path / "out" / "bonds.parquet", workers=1)
    got = pd.read_parquet(tmp_path / "out" / B.PAID_IN.name)
    assert got[["deal", "month", "source", "what", "amount"]].values.tolist() == [["e", 1, "lender", "fee", 300_000.0], ["e", 2, "lender", "fee", 275_000.0], ["e", 2, "lender", "cash", 2_000_000.0],
                                                                                  ["h", 1, "account", "cash", 300.0], ["h", 2, "account", "cash", 200.0]]
    assert pd.read_parquet(tmp_path / "out" / B.OWED.name).values.tolist() == [["h", 1, OWED]]
