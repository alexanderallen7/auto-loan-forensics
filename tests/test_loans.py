"""Whole made-up deals through the loader: how loans end, which file is the pool, and what counts as a loss."""
from __future__ import annotations

import datetime as dt
import random

import numpy as np
import pytest

from alf.ingest import absee
from alf.ingest import loans as L
from alf.ingest import rules as R

from made_up import loan_xml, record, zipped

SALE = dt.date(2024, 1, 20)
CUTOFF = 2024 * 12                                               # January 2024 is month 1


def row(name: str, month: int, begin: float, end: float, **over) -> dict:
    """One loan in one month. Fields the test does not name are filled in."""
    y, m = divmod(CUTOFF + month - 1, 12)
    base = dict(assetNumber=name, reportingPeriodBeginningDate=f"{m + 1:02d}-01-{y}", reportingPeriodEndingDate=f"{m + 1:02d}-28-{y}",
                reportingPeriodBeginningLoanBalanceAmount=f"{begin:.2f}", reportingPeriodActualEndBalanceAmount=f"{end:.2f}",
                actualPrincipalCollectedAmount=f"{max(0, begin - end):.2f}", actualInterestCollectedAmount="50.00",
                currentDelinquencyStatus="0", originalInterestRatePercentage="0.1800", nextReportingPeriodPaymentAmountDue="400.00")
    return record(1, random.Random(name), **{**base, **over})


def made_file(rows: list[dict], filed: dt.date, accession: str, name: str = "loans.xml") -> L.File:
    xml = loan_xml(rows)
    return L.File(accession=accession, form="ABS-EE", filed=filed, name=name, zip_bytes=1, fetched_bytes=1,
                  xml_bytes=len(xml), sha256="", batch=L._small(absee.read([xml])))


def monthly(month: int, rows: list[dict], **more) -> L.File:
    y, m = divmod(CUTOFF + month, 12)
    return made_file(rows, dt.date(y, m + 1, 15 + more.get("late", 0)), more.get("accession", f"m{month}"))


def assemble(deal: str, sale: dt.date, files: list[L.File], cutoff: dt.date | None = None, stated: float | None = None):
    """A deal's files through both steps: lined up as filed, then made alike."""
    h, facts, listing, notes = L.line_up(deal, sale, files, cutoff, stated)
    loans, months, pool, notes = R.work_out(h, facts, notes)
    totals = {r["period"]: {f"pool_{k}": v for k, v in r.items()} for r in pool.to_pylist()}
    return loans, months, [{**r, **(totals.get(r["period"], {}) if r["role"] == "month" else {})} for r in listing], notes


def by_name(loans) -> dict[str, dict]:
    return {r["asset"]: r for r in loans.to_pylist()}


def filler(month: int, n: int = 40) -> list[dict]:
    return [row(f"F{i}", month, 10_000 - 100 * month + 100, 10_000 - 100 * month) for i in range(n)]


def test_a_loan_dropped_after_payoff_ends_like_one_kept_in_the_file():
    files = [monthly(1, [*filler(1), row("DROPPED", 1, 900, 380), row("KEPT", 1, 900, 380), row("LATE", 1, 900, 380, currentDelinquencyStatus="75"),
                         row("BIG", 1, 9000, 8800)]),
             monthly(2, [*filler(2), row("KEPT", 2, 380, 0, zeroBalanceCode="1")]),
             monthly(3, [*filler(3), row("KEPT", 3, 0, 0, zeroBalanceCode="1")])]
    loans, months, _, notes = assemble("made-up-2024-1", SALE, files)
    got = by_name(loans)
    assert (got["KEPT"]["ending"], got["KEPT"]["end_month"]) == (R.PAID_OFF, 2)
    assert (got["DROPPED"]["ending"], got["DROPPED"]["end_month"]) == (R.PAID_OFF, 2)
    assert (got["LATE"]["ending"], got["LATE"]["end_month"]) == (R.UNEXPLAINED, 1)   # 75 days late, then gone: not called a payoff
    assert (got["BIG"]["ending"], got["BIG"]["end_month"]) == (R.PAID_OFF, 2)        # four Honda files left out the loans paid off that month
    assert got["F0"]["ending"] == R.OPEN and got["F0"]["end_month"] == 3
    assert notes["first_period"] == CUTOFF and notes["months"] == 3


def test_the_first_monthly_file_decides_which_launch_file_is_the_deal():
    early = [row(f"F{i}", 0, 10_100, 10_000) for i in range(41)]  # one loan paid off before the first report
    extra = [row(f"X{i}", 0, 10_100, 10_000) for i in range(15)]
    preliminary = made_file([*early, *extra], SALE - dt.timedelta(days=12), "p1")
    final = made_file(early, SALE - dt.timedelta(days=12), "p2")
    for launch in ([preliminary, final], [final, preliminary]):
        loans, _, listing, notes = assemble("made-up-2024-1", SALE, [*launch, monthly(1, filler(1)), monthly(2, filler(2))])
        assert loans.num_rows == 41 and notes["launch_used"]
        assert {r["accession"]: r["role"] for r in listing}["p1"] == "launch, not used"
        gone = by_name(loans)["F40"]
        assert (gone["opening_balance"], gone["ending"], gone["end_month"], gone["total_principal"]) == (1_000_000, R.PAID_OFF, 1, 1_000_000)


def test_an_amended_month_replaces_the_first_version():
    wrong = monthly(2, [row(f"F{i}", 2, 9_900, 5_000) for i in range(40)])
    right = monthly(2, filler(2), late=5, accession="m2a")
    loans, months, listing, _ = assemble("made-up-2024-1", SALE, [monthly(1, filler(1)), wrong, right])
    assert set(months.filter(months["month"].to_numpy() == 2)["balance"].to_pylist()) == {980_000}
    assert {r["accession"]: r["role"] for r in listing} == {"m1": "month", "m2": "replaced", "m2a": "month"}


def test_a_filing_made_without_its_loans_is_skipped_only_when_it_was_corrected():
    """Hyundai 2026-B filed a month without its loan file and corrected it the same day."""
    filed = lambda form, day: {"form": form, "filed": dt.date(2026, 12, day)}
    empty = filed("ABS-EE", 17)
    assert L.corrected_soon(empty, [empty, filed("ABS-EE/A", 17)]) and L.corrected_soon(empty, [empty, filed("ABS-EE/A", 31)])
    assert not L.corrected_soon(empty, [empty, filed("ABS-EE", 18)]) and not L.corrected_soon(empty, [empty, filed("ABS-EE/A", 16)])


def test_a_file_split_in_two_is_read_as_one():
    whole = filler(1)
    halves = [made_file(whole[:20], dt.date(2024, 2, 15), "m1", "a.xml"), made_file(whole[20:], dt.date(2024, 2, 15), "m1", "b.xml")]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [*halves, monthly(2, filler(2))])
    assert loans.num_rows == 40 and notes["never_reported"] == 0


def off(name: str, month: int, amount: float, **over) -> dict:
    return row(name, month, over.pop("begin", 0), over.pop("end", 0), chargedoffPrincipalAmount=f"{amount:.2f}", zeroBalanceCode="4",
               actualInterestCollectedAmount="0.00", actualPrincipalCollectedAmount="0.00", **over)


def test_a_charge_off_is_counted_once():
    files = [monthly(1, [*filler(1), off("R", 1, 7000, begin=7000)]),
             monthly(2, [*filler(2), off("R", 2, 7000, recoveredAmount="2500.00", repossessedProceedsAmount="2400.00")]),
             monthly(3, [*filler(3), off("R", 3, 0, repossessedProceedsAmount="2400.00")])]
    loans, _, listing, notes = assemble("made-up-2024-1", SALE, files)
    r = by_name(loans)["R"]
    assert (r["ending"], r["end_month"]) == (R.CHARGED_OFF, 1)
    assert (r["total_chargeoff"], r["total_recovery"], r["total_repo_proceeds"]) == (700_000, 250_000, 240_000)
    assert notes["repeated_chargeoffs"] == 1
    assert [x["pool_chargeoff"] for x in listing] == [700_000, 0, 0]


@pytest.mark.parametrize("filed_as_negative", [True, False])
def test_a_loan_that_comes_back_takes_its_charge_off_back(filed_as_negative):
    back = row("B", 3, 0, 6500, actualPrincipalCollectedAmount="0.00", **({"chargedoffPrincipalAmount": "-7000.00"} if filed_as_negative else {}))
    files = [monthly(1, [*filler(1), row("B", 1, 7200, 7000)]), monthly(2, [*filler(2), off("B", 2, 7000, begin=7000)]),
             monthly(3, [*filler(3), back]), monthly(4, [*filler(4), row("B", 4, 6500, 6300)])]
    loans, _, listing, notes = assemble("made-up-2024-1", SALE, files)
    b = by_name(loans)["B"]
    assert b["total_chargeoff"] == 0 and b["last_balance"] == 630_000
    assert (b["ending"], b["end_month"]) == (R.CHARGED_OFF, 2)    # what the file said at the time still stands
    assert notes["returned_loans"] == 1
    assert b["total_principal"] == 20_000 + 50_000 + 20_000       # the 500 missing from the balance was paid
    assert [x["pool_chargeoff"] for x in listing] == [0, 700_000, -700_000, 0]


def test_a_repurchase_beats_a_payoff_code_and_two_codes_are_both_read():
    files = [monthly(1, [*filler(1), row("S", 1, 500, 0, zeroBalanceCode=["3", "1"], repurchaseAmount="500.00")]), monthly(2, filler(2))]
    loans, *_ = assemble("made-up-2024-1", SALE, files)
    assert by_name(loans)["S"]["ending"] == R.REMOVED


@pytest.mark.parametrize("rate,pti,fee", [("18.00", "10.42", "1.00"), ("0.1800", "0.1042", "0.0008"), ("0.1800", "0.1042", "0.0100")])
def test_every_unit_ends_up_the_same(rate, pti, fee):
    over = dict(originalInterestRatePercentage=rate, paymentToIncomePercentage=pti, servicingFeePercentage=fee)
    rows = lambda m: [row(f"F{i}", m, 10_100, 10_000, **over) for i in range(30)]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [monthly(1, rows(1)), monthly(2, rows(2))])
    r = loans.to_pylist()[0]
    assert (r["rate"], r["pti"], r["servicing_fee"]) == (180_000, 104_200, 10_000)
    assert notes["servicing_fee"] == pytest.approx(0.01)


def test_a_rate_that_cannot_be_right_stops_the_deal():
    rows = lambda m: [row(f"F{i}", m, 10_100, 10_000, originalInterestRatePercentage="0.4500") for i in range(30)]
    with pytest.raises(RuntimeError, match="cannot be right"):
        assemble("made-up-2024-1", SALE, [monthly(1, rows(1))])


def test_a_loan_that_drops_out_was_paid_what_it_owed():
    """In October 2025 a Honda file left out 1,252 loans, and that month's report has their balances as prepayments."""
    files = [monthly(1, [*filler(1), row("GONE", 1, 9000, 8800), row("CODED", 1, 9000, 8800), row("LATE", 1, 9000, 8800, currentDelinquencyStatus="60")]),
             monthly(2, [*filler(2), row("CODED", 2, 8800, 8600, zeroBalanceCode="1")]), monthly(3, filler(3))]
    loans, months, listing, notes = assemble("made-up-2024-1", SALE, files)
    got = by_name(loans)
    month_of = lambda name: [r for r in months.to_pylist() if r["loan"] == got[name]["loan"]]
    gone = month_of("GONE")[-1]
    assert (gone["month"], gone["principal"], gone["balance"]) == (2, 880_000, 0)
    assert gone["interest"] == round(880_000 * 0.18 / 12)         # a month at its own rate
    assert (got["GONE"]["total_principal"], got["GONE"]["last_balance"], got["GONE"]["last_month"]) == (900_000, 0, 2)
    assert (got["CODED"]["ending"], got["CODED"]["end_month"]) == (R.PAID_OFF, 2)          # the code came a month before the money
    assert (month_of("CODED")[-1]["month"], month_of("CODED")[-1]["principal"]) == (3, 860_000)
    assert got["LATE"]["total_principal"] == 20_000               # two payments behind: nobody knows what became of it
    assert notes["dropped_out"] == 2 and notes["dropped_out_cents"] == 880_000 + 860_000
    pool = 40 * 1_000_000 + 3 * 900_000
    assert abs(notes["money_missing"] - 880_000 / pool) < 1e-9    # what is still missing is the late loan's balance


def test_a_loan_in_no_monthly_file_was_paid_off_before_month_1_ended():
    launch = made_file([row(f"F{i}", 0, 10_100, 10_000, currentDelinquencyStatus="75" if i == 401 else "0") for i in range(402)], SALE - dt.timedelta(days=1), "p")
    loans, months, _, notes = assemble("made-up-2024-1", SALE, [launch, monthly(1, filler(1, 400)), monthly(2, filler(2, 400))])
    paid, late = by_name(loans)["F400"], by_name(loans)["F401"]
    assert (paid["ending"], paid["end_month"], paid["total_principal"], paid["last_month"]) == (R.PAID_OFF, 1, 1_000_000, 1)
    assert paid["total_interest"] == round(1_000_000 * 0.18 / 12)
    assert (late["ending"], late["total_principal"], late["last_month"]) == (R.UNEXPLAINED, 0, 0)


def test_a_second_large_file_in_a_zip_is_kept_and_a_small_one_is_not():
    from alf.sec import zipread
    noise = random.Random(4)
    part = lambda: bytes(noise.randrange(256) for _ in range(40_000))
    body = zipped({"a.xml": part(), "b.xml": part(), "notes.xml": b"<c/>", "all.txt": part() * 3})
    names = [e.name for e in zipread.pick_loans(zipread.list_entries(body, len(body)))]
    assert names == ["a.xml", "b.xml"]


def varied(name: str, month: int, begin: float, end: float, i: int, **over) -> dict:
    """A loan whose facts depend on i, so it can be known again under another number."""
    facts = dict(originalLoanAmount=f"{12_000 + 37 * i:.2f}", vehicleValueAmount=f"{11_000 + 53 * i:.2f}", obligorCreditScore=str(450 + i % 300),
                 originationDate=f"{1 + i % 12:02d}/2023", originalLoanTerm=str(60 + 12 * (i % 2)))
    return row(name, month, begin, end, **{**facts, **over})


def test_loans_given_new_numbers_are_known_again():
    n = 60
    begin = lambda i, m: 10_000 + 10 * i - 100 * (m - 1)
    old = lambda m: [varied(f"10{i:04d}", m, begin(i, m), begin(i, m) - 100, i) for i in range(n)]
    new = lambda m: [varied(f"ZZ{(i * 7919) % 9973:05d}", m, begin(i, m), begin(i, m) - 100, i) for i in range(n)]
    twins = lambda f, m, a, b: [varied(f(a), m, begin(90, m), begin(90, m) - 100, 99), varied(f(b), m, begin(95, m), begin(95, m) - 100, 99)]
    files = [monthly(1, old(1) + twins(str, 1, "A", "B")), monthly(2, old(2) + twins(str, 2, "A", "B")),
             monthly(3, new(3) + twins(str, 3, "Y", "X")), monthly(4, new(4) + twins(str, 4, "Y", "X"))]
    loans, months, _, notes = assemble("made-up-2024-1", SALE, files)
    assert loans.num_rows == n + 2 and notes["renumbered"] == [{"month": 3, "loans": n + 2, "not_matched": 0}]
    assert set(loans["ending"].to_pylist()) == {R.OPEN}
    got = by_name(loans)
    for i in (0, 17, 59):                                       # each loan keeps its own balances
        assert got[f"10{i:04d}"]["last_balance"] == round(100 * (begin(i, 4) - 100))
    assert (got["A"]["last_balance"], got["B"]["last_balance"]) == (100 * (begin(90, 4) - 100), 100 * (begin(95, 4) - 100))
    assert notes["added_later"] == 0 and notes["balance_jumps"] == 0


def test_a_loan_given_more_time_is_still_known_by_its_facts():
    """BMW numbered its loans again after some had been extended, which moves the month they end."""
    late = lambda name, m, end: {**varied(name, m, 9000 - 100 * m, 8900 - 100 * m, 70), "loanMaturityDate": end}
    files = [monthly(1, [*filler(1), late("A", 1, "03/2029")]), monthly(2, [*filler(2), late("B", 2, "05/2029")])]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    assert notes["renumbered"] == [{"month": 2, "loans": 1, "not_matched": 0}] and by_name(loans)["A"]["last_balance"] == 870_000


def test_a_first_month_filed_on_the_smaller_of_two_pools():
    """World Omni 2024-A: the second month's file shows the pool that was sold."""
    many = lambda m, n: [varied(f"A{i}", m, 6000 - 100 * m, 5900 - 100 * m, i) for i in range(n)]
    small, large = (made_file(many(0, n), SALE - dt.timedelta(days=8), f"l{n}") for n in (80, 100))
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [small, large, monthly(1, many(1, 80)), monthly(2, many(2, 100)), monthly(3, many(3, 100))])
    assert loans.num_rows == 100 and notes["added_later"] == 0 and notes["launch_used"]
    left_out = by_name(loans)["A90"]
    assert left_out["opening_balance"] == 590_000 and left_out["last_balance"] == 560_000
    # The month it was left out of counts: what its balance fell by, and interest at its own 18%.
    assert left_out["total_principal"] == 30_000 and left_out["total_interest"] == 10_000 + round(590_000 * 0.18 / 12) and notes["listed_late"] == 20


def test_what_was_paid_before_the_cutoff_is_not_the_deals():
    """Hyundai 2023-B shows loans from the first of the month and was cut off on the fifth."""
    silent = lambda i: row(f"S{i}", 1, 10_000, 9_600, actualPrincipalCollectedAmount="0.00", actualInterestCollectedAmount="0.00")
    files = [monthly(1, [*filler(1), *(silent(i) for i in range(10))]), monthly(2, [*filler(2), *(row(f"S{i}", 2, 9_600, 9_500) for i in range(10))])]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    s = by_name(loans)["S3"]
    assert (s["opening_balance"], s["total_principal"], s["last_balance"]) == (960_000, 10_000, 950_000)
    assert notes["paid_before_cutoff"] == 10 and notes["paid_before_cutoff_cents"] == 400_000 and notes["unexplained_either_way"] == 0
    few = [monthly(1, [*filler(1, 4000), silent(0)]), monthly(2, filler(2, 4000))]
    assert assemble("made-up-2024-1", SALE, few)[3]["paid_before_cutoff"] == 0          # a slip in one loan changes nothing


def test_bmws_principal_is_what_the_balance_fell_by():
    off = lambda m, by: row("B", m, 10_000 - 100 * m, 9_900 - 100 * m, actualPrincipalCollectedAmount=f"{100 + by:.2f}")
    files = [monthly(1, [*filler(1), off(1, 140)]), monthly(2, [*filler(2), off(2, -5)])]
    assert by_name(assemble("bmw-2024-1", SALE, files)[0])["B"]["total_principal"] == 20_000
    assert by_name(assemble("made-up-2024-1", SALE, files)[0])["B"]["total_principal"] == 33_500


def test_a_launch_file_with_other_numbers_is_matched_by_its_facts():
    """Nissan 2025-B numbered its loans anew after the launch."""
    many = lambda name, m: [varied(f"{name}{i}", m, 6000 - 100 * m, 5900 - 100 * m, i) for i in range(60)]
    launch = made_file(many("L", 0), SALE - dt.timedelta(days=8), "l")
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [launch, monthly(1, many("M", 1)), monthly(2, many("M", 2))])
    assert loans.num_rows == 60 and notes["known_at_sale"] == 1.0 and notes["launch_used"] and notes["launch_files_renumbered"] == 1
    assert by_name(loans)["L7"]["launch_balance"] == 590_000


def test_a_file_with_new_numbers_is_read_again_with_its_facts():
    slim = lambda f: setattr(f.batch, "columns", {k: v for k, v in f.batch.columns.items() if k not in L.FACTS}) or f
    rows = lambda names, m: [varied(x, m, 5000, 4900, i) for i, x in enumerate(names)]
    a, b = [f"A{i}" for i in range(50)], [f"B{i}" for i in range(50)]
    files = [monthly(1, rows(a, 1)), slim(monthly(2, rows(a, 2))), slim(monthly(3, rows(b, 3))), slim(monthly(4, rows(b, 4)))]
    asked = []
    out = L.with_new_numbers(files, SALE, lambda f: asked.append(f.accession) or [monthly(3, rows(b, 3))])
    assert asked == ["m3"] and len(out) == 4
    loans, _, _, notes = assemble("made-up-2024-1", SALE, out)
    assert set(loans["ending"].to_pylist()) == {R.OPEN} and notes["renumbered"][0]["loans"] == 50


def test_two_loans_filed_under_one_number_are_kept_apart():
    """Exeter 2024-1 did this for three months, then gave one loan of each pair a new number."""
    slim = lambda f: setattr(f.batch, "columns", {k: v for k, v in f.batch.columns.items() if k not in L.FACTS}) or f
    many = lambda m: [varied(f"A{i}", m, 6000 - 100 * m, 5900 - 100 * m, i) for i in range(50)]
    pair = lambda m, a, b: [varied(a, m, 9000 - 100 * m, 8900 - 100 * m, 70), varied(b, m, 4000 - 100 * m, 3900 - 100 * m, 71)]
    whole = {m: monthly(m, [*many(m), *(pair(m, "SAME", "SAME") if m < 4 else pair(m, "SAME", "NEW"))]) for m in (1, 2, 3, 4, 5)}
    files = [whole[1], whole[2], *(slim(monthly(m, [*many(m), *(pair(m, "SAME", "SAME") if m < 4 else pair(m, "SAME", "NEW"))])) for m in (3, 4, 5))]
    asked = []
    out = L.with_new_numbers(files, SALE, lambda f: asked.append(f.accession) or [whole[int(f.accession[1:])]])
    assert asked == ["m3", "m4"]                                # month 3 repeats the shared number, month 4 brings a new one
    loans, _, _, notes = assemble("made-up-2024-1", SALE, out)
    assert loans.num_rows == 52 and set(loans["ending"].to_pylist()) == {R.OPEN} and notes["added_later"] == notes["repeated_loans"] == 0
    twins = sorted((r["amount"], r["last_balance"], r["total_principal"]) for r in loans.to_pylist() if r["asset"] == "SAME")
    assert twins == [(100 * (12_000 + 37 * 70), 840_000, 50_000), (100 * (12_000 + 37 * 71), 340_000, 50_000)]


def test_a_row_for_a_new_loan_never_takes_the_place_of_a_loan_that_is_still_there():
    rows = lambda m: [varied(f"A{i}", m, 6000 - 100 * m, 5900 - 100 * m, i) for i in range(20)]
    files = [monthly(1, rows(1)), monthly(2, [*rows(2), varied("COPY", 2, 700, 600, 4)])]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    assert loans.num_rows == 20 and by_name(loans)["A4"]["last_balance"] == 570_000 and notes["added_later"] == 1


def test_a_recovery_shown_again_as_principal_is_not_counted_twice():
    files = [monthly(1, [*filler(1), off("R", 1, 7000, begin=7000)]),
             monthly(2, [*filler(2), row("R", 2, 0, 0, recoveredAmount="2500.00", actualPrincipalCollectedAmount="2500.00", actualInterestCollectedAmount="0.00", zeroBalanceCode="4")])]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    r = by_name(loans)["R"]
    assert (r["total_principal"], r["total_recovery"]) == (0, 250_000) and notes["recoveries_shown_as_principal_cents"] == 250_000


def test_a_loan_bought_back_is_paid_for_at_its_balance():
    files = [monthly(1, [*filler(1), row("S", 1, 5000, 4800)]),
             monthly(2, [*filler(2), row("S", 2, 4800, 0, zeroBalanceCode="3", actualPrincipalCollectedAmount="0.00", otherPrincipalAdjustmentAmount="4800.00")]), monthly(3, filler(3))]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    s = by_name(loans)["S"]
    assert (s["ending"], s["total_repurchase"], s["total_principal"]) == (R.REMOVED, 480_000, 20_000)
    assert notes["bought_back"] == 1


def test_a_loan_bought_back_while_its_balance_still_shows_is_paid_for_too():
    """Ford and Ally mark a loan as bought back and leave its balance in that last record. Ally's reports print the same sums as paid."""
    taken = lambda name, end, **more: row(name, 2, 4800, end, zeroBalanceCode="3", **more)
    files = [monthly(1, [*filler(1), *(row(n, 1, 5000, 4800) for n in ("PLAIN", "SHORT", "PRICED"))]),
             monthly(2, [*filler(2), taken("PLAIN", 4600), taken("SHORT", 4600, actualPrincipalCollectedAmount="150.00"), taken("PRICED", 4600, repurchaseAmount="4650.00")]), monthly(3, filler(3))]
    loans, months, _, notes = assemble("made-up-2024-1", SALE, files)
    for name, paid, principal in (("PLAIN", 460_000, 40_000), ("SHORT", 465_000, 35_000), ("PRICED", 465_000, 40_000)):
        s = by_name(loans)[name]
        assert (s["ending"], s["end_month"], s["total_repurchase"], s["total_principal"], s["last_balance"]) == (R.REMOVED, 2, paid, principal, 0), name
    assert notes["bought_back"] == 2 and notes["bought_back_cents"] == 925_000
    assert abs(notes["money_missing"] - 5_000 / (40 * 1_000_000 + 3 * 500_000)) < 1e-9        # the $50 of interest in PRICED's price


# Which files are months of the deal ---------------------------------------------------------------

ENDS = dt.date(2023, 12, 31)                                     # the cutoff: January 2024 is the first month


def pool_file(month: int, filed: dt.date, accession: str, first: int | None = None, **over) -> L.File:
    """Forty loans that each pay 100 a month. `first` is the first month a longer period covers."""
    begins = first or month
    rows = [row(f"F{i}", month, 10_100 - 100 * begins, 10_000 - 100 * month, **over) for i in range(40)]
    return made_file(rows, filed, accession)


def test_a_month_filed_before_the_sale_still_counts():
    """Ford 2020-A sold in May, with April's file already out."""
    files = [pool_file(0, dt.date(2024, 2, 20), "state"), pool_file(1, dt.date(2024, 2, 20), "january"), pool_file(2, dt.date(2024, 3, 15), "february")]
    launch, months = L.sort_out(files, dt.date(2024, 2, 25), ENDS)
    assert [f.accession for f in launch] == ["state"] and [f.accession for f in months] == ["january", "february"]


def test_a_launch_month_is_dropped_when_the_next_file_covers_it_again():
    """Mercedes-Benz 2020-1 filed May before the sale, then one file for May and June together."""
    files = [pool_file(1, dt.date(2024, 2, 20), "january"), pool_file(2, dt.date(2024, 3, 15), "both", first=1), pool_file(3, dt.date(2024, 4, 15), "march")]
    launch, months = L.sort_out(files, dt.date(2024, 2, 25), ENDS)
    assert [f.accession for f in launch] == ["january"] and [f.accession for f in months] == ["both", "march"]


def test_the_state_at_the_cutoff_filed_after_the_sale_is_not_a_month():
    """Ally 2019-1 filed December again with the first two months."""
    files = [pool_file(0, dt.date(2024, 1, 10), "state"), pool_file(0, dt.date(2024, 3, 15), "again"), pool_file(1, dt.date(2024, 3, 15), "january")]
    launch, months = L.sort_out(files, SALE, ENDS)
    assert [f.accession for f in launch] == ["state", "again"] and [f.accession for f in months] == ["january"]


def test_a_month_mostly_before_the_cutoff_belongs_to_the_lender():
    """Exeter 2022-1's cutoff is January 23, so January's file shows the pool before the deal."""
    files = [pool_file(1, dt.date(2024, 2, 8), "january"), pool_file(2, dt.date(2024, 3, 15), "february")]
    launch, months = L.sort_out(files, dt.date(2024, 2, 20), dt.date(2024, 1, 23))
    assert [f.accession for f in launch] == ["january"] and [f.accession for f in months] == ["february"]
    late = [pool_file(1, dt.date(2024, 3, 1), "january"), pool_file(2, dt.date(2024, 3, 15), "february")]
    assert [f.accession for f in L.sort_out(late, dt.date(2024, 2, 20), dt.date(2024, 1, 5))[1]] == ["january", "february"]


def test_a_file_that_ends_at_the_balance_in_the_prospectus_is_the_pool_and_not_a_month():
    """Drive 2017-3 labels its launch file with the whole of September, and its cutoff was September 10."""
    files = [pool_file(1, dt.date(2024, 2, 8), "january"), pool_file(2, dt.date(2024, 3, 15), "february")]
    sale, cutoff = dt.date(2024, 2, 20), dt.date(2024, 1, 10)
    assert [f.accession for f in L.sort_out(files, sale, cutoff)[1]] == ["january", "february"]
    launch, months = L.sort_out(files, sale, cutoff, stated=40 * 9_900.0)
    assert [f.accession for f in launch] == ["january"] and [f.accession for f in months] == ["february"]


def test_a_launch_file_that_shows_most_of_the_pool_describes_the_loans_it_lists():
    """Exeter 2023-1 added 529 loans between the launch and the closing. A larger, earlier pool counts the same way."""
    launch = made_file([row(f"F{i}", 0, 10_100, 10_000, obligorCreditScore="555") for i in range(45) if i >= 5], dt.date(2024, 1, 10), "launch")
    first = monthly(1, [row(f"F{i}", 1, 10_000, 9_900, obligorCreditScore="600") for i in range(40)])
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [launch, first, monthly(2, filler(2))], ENDS)
    got = by_name(loans)
    assert loans.num_rows == 40 and "F44" not in got                              # not a loan that paid off early: it was never in the deal
    assert not notes["launch_used"] and notes["known_at_sale"] == 35 / 40 and notes["known_filed"] == "2024-01-10"
    told = lambda r: (r["in_launch_file"], r["score"], r["launch_balance"])
    assert told(got["F0"]) == (False, 600, None) and told(got["F9"]) == (True, 555, 1_000_000)
    few = made_file([row(f"F{i}", 0, 10_100, 10_000) for i in range(20)], dt.date(2024, 1, 10), "launch")
    assert assemble("made-up-2024-1", SALE, [few, first, monthly(2, filler(2))], ENDS)[3]["known_at_sale"] == 0


def test_what_was_known_at_the_sale_comes_from_the_file_public_by_then():
    """Exeter 2023-2 filed its exact pool six weeks after the sale. A preliminary file with nearly all of it was out before."""
    early = made_file([row(f"F{i}", 0, 10_200, 10_100, currentDelinquencyStatus="20") for i in range(38)], dt.date(2024, 1, 10), "early")
    exact = made_file([row(f"F{i}", 0, 10_100, 10_000, currentDelinquencyStatus="5") for i in range(41)], dt.date(2024, 2, 20), "exact")
    files = [early, exact, monthly(1, [row(f"F{i}", 1, 10_000, 9_900) for i in range(40)], late=10), monthly(2, filler(2))]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files, ENDS)
    got = by_name(loans)
    assert notes["launch_used"] and notes["launch_file"]["filed"] == "2024-02-20" and notes["known_filed"] == "2024-01-10"
    assert loans.num_rows == 41 and notes["known_at_sale"] == pytest.approx(38 / 41)            # the exact file's extra loan paid off before the first month
    state = lambda r: (r["in_launch_file"], r["launch_balance"], r["launch_days_late"], r["opening_balance"], r["days_late_0"])
    assert state(got["F3"]) == (True, 1_010_000, 20, 1_000_000, 5) and state(got["F39"]) == (False, None, None, 1_000_000, 5)


def test_a_first_month_filed_by_the_sale_tells_the_facts_and_how_late_each_loan_was():
    """AmeriCredit 2022-1's only file before the sale covers the first month of the deal."""
    first = made_file([*filler(1), row("GONE", 1, 5000, 0, zeroBalanceCode="1"), row("LATE", 1, 5000, 5000, currentDelinquencyStatus="33")], dt.date(2024, 1, 15), "first")
    later = [monthly(m, [*filler(m), row("LATE", m, 5000, 5000, currentDelinquencyStatus="61")]) for m in (2, 3)]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [first, *later], ENDS)
    gone, late = by_name(loans)["GONE"], by_name(loans)["LATE"]
    assert not notes["launch_used"] and notes["known_at_sale"] == 1
    assert (late["launch_balance"], late["launch_days_late"]) == (500_000, 33)
    assert (gone["launch_balance"], gone["launch_days_late"], gone["ending"]) == (500_000, 0, R.PAID_OFF)      # its opening balance, and not that it was gone a month later


def test_the_larger_of_two_pools_filed_by_the_sale_describes_the_loans():
    """World Omni 2022-B filed a pool of 38,182 loans and one of 44,920 on the same day, before the sale, and sold the larger one."""
    pool = lambda n, name, **over: made_file([row(f"F{i}", 1, 10_000, 9_900, **over) for i in range(n)], dt.date(2024, 1, 10), name)
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [pool(32, "small", obligorCreditScore="600"), pool(40, "large", obligorCreditScore="700"), monthly(2, filler(2))], ENDS)
    assert notes["known_at_sale"] == 1 and {(r["in_launch_file"], r["score"], r["launch_balance"]) for r in loans.to_pylist()} == {(True, 700, 1_000_000)}


def test_a_launch_file_that_misses_a_few_loans_still_describes_them():
    """The first month's file, public by then as well, lists them all. It shows the loans a month after the cutoff."""
    launch = made_file([row(f"F{i}", 0, 10_100, 10_000, currentDelinquencyStatus="5") for i in range(99)], dt.date(2024, 1, 10), "launch")
    first = made_file([row(f"F{i}", 1, 10_000, 9_900, currentDelinquencyStatus="30") for i in range(100)], dt.date(2024, 1, 15), "first")
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [launch, first, monthly(2, filler(2, 100))], ENDS)
    assert notes["known_at_sale"] == 0.99 and by_name(loans)["F0"]["launch_days_late"] == 5


# One meaning for each money column -----------------------------------------------------------------

def last_two(name: str, *rows: dict) -> tuple[dict, dict]:
    """A deal with one loan of interest over a few months, and its totals."""
    files = [monthly(m, [*filler(m, 60), r]) for m, r in enumerate(rows, 1)]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    return by_name(loans)[name], notes


def test_a_few_dollars_written_off_at_payoff_is_not_a_default():
    got, _ = last_two("X", row("X", 1, 9000, 8800), row("X", 2, 8800, 0, actualPrincipalCollectedAmount="8791.00", chargedoffPrincipalAmount="9.00", zeroBalanceCode="1"))
    assert (got["ending"], got["total_chargeoff"]) == (R.PAID_OFF, 900)
    got, _ = last_two("X", row("X", 1, 9000, 8800), row("X", 2, 8800, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="8800.00", zeroBalanceCode="4"))
    assert (got["ending"], got["end_month"]) == (R.CHARGED_OFF, 2)


def test_the_code_alone_counts_only_while_something_is_owed():
    got, _ = last_two("X", row("X", 1, 9000, 0, zeroBalanceCode="1"), row("X", 2, 0, 0, zeroBalanceCode="4"))
    assert (got["ending"], got["end_month"]) == (R.PAID_OFF, 1)


def test_the_cost_of_taking_a_car_back_comes_off_recoveries():
    got, _ = last_two("X", row("X", 1, 9000, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="9000.00", zeroBalanceCode="4", repossessedProceedsAmount="-400.00"),
                      row("X", 2, 0, 0, zeroBalanceCode="4", recoveredAmount="3000.00", repossessedProceedsAmount="3000.00"),
                      row("X", 3, 0, 0, zeroBalanceCode="4", recoveredAmount="-50.00", repossessedProceedsAmount="-50.00"))
    assert got["total_recovery"] == (3000 - 400 - 50) * 100       # the 50 is already in the recovery column


def test_americredit_keeps_sale_proceeds_apart_from_other_recoveries():
    rows = {1: row("X", 1, 9000, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="9000.00", zeroBalanceCode="4", repossessedProceedsAmount="4000.00"),
            2: row("X", 2, 0, 0, zeroBalanceCode="4", recoveredAmount="300.00", repossessedProceedsAmount="-120.00"),
            3: row("X", 3, 0, 0, zeroBalanceCode="4", recoveredAmount="60.00", repossessedProceedsAmount="60.00")}
    files = [monthly(m, [*filler(m), r]) for m, r in rows.items()]
    for deal, back in (("americredit-2024-1", 4000 + 300 - 120 + 60 + 60), ("santander-drive-2024-1", 300 - 120 + 60)):
        assert by_name(assemble(deal, SALE, files)[0])["X"]["total_recovery"] == back * 100


def test_a_payment_that_bounced_comes_off_principal():
    got, _ = last_two("X", row("X", 1, 9000, 8800), row("X", 2, 8800, 9000, actualPrincipalCollectedAmount="0", otherPrincipalAdjustmentAmount="-200.00"))
    assert got["total_principal"] == 0 and got["total_adjustment"] == 0


def net_filer(extra: list) -> L.pa.Table:
    """Thirty charged-off loans filed the way Ally files them: the loss after the car was sold, and each
    later recovery as a negative charge-off."""
    one = [row(f"N{i}", 1, 10_000, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="6000.00", repossessedProceedsAmount="4000.00", zeroBalanceCode="4") for i in range(30)]
    two = [row(f"N{i}", 2, 0, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="-500.00", recoveredAmount="500.00", zeroBalanceCode="4") for i in range(30)]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, [monthly(1, [*filler(1), *one]), monthly(2, [*filler(2), *two])])
    assert notes["chargeoffs_filed_net"]
    return loans


def test_net_charge_offs_are_split_into_the_loss_and_what_came_back():
    got = by_name(net_filer([]))["N3"]
    assert (got["total_chargeoff"], got["total_recovery"]) == (10_000_00, 4_500_00)
    assert got["total_chargeoff"] - got["total_recovery"] == (6000 - 500) * 100       # the net the lender filed


def test_recoveries_filed_with_the_wrong_sign_are_turned_round():
    got, notes = last_two("X", row("X", 1, 9000, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="9000.00", zeroBalanceCode="4"),
                          row("X", 2, 0, 0, zeroBalanceCode="4", recoveredAmount="-2500.00"))
    assert notes["recoveries_filed_negative"] and got["total_recovery"] == 2500_00


def test_volkswagens_write_offs_at_payoff_count_as_losses():
    rows = [row("V", 1, 9000, 0, actualPrincipalCollectedAmount="8700.00", otherPrincipalAdjustmentAmount="300.00", zeroBalanceCode="1")]
    for deal, loss in (("volkswagen-2024-1", 300_00), ("toyota-2024-a", 0)):
        loans, *_ = assemble(deal, SALE, [monthly(1, [*filler(1), *rows]), monthly(2, filler(2))])
        got = by_name(loans)["V"]
        assert (got["total_chargeoff"], got["ending"]) == (loss, R.PAID_OFF)


def test_a_stored_deal_comes_back_the_same(tmp_path, monkeypatch):
    """The rules run on what was stored, so nothing they need may be lost on the way: loans kept in the
    file for good after they end, loans dropped and seen again, and a code that turns up late."""
    monkeypatch.setattr(L, "RAW_LOANS", tmp_path / "a"), monkeypatch.setattr(L, "RAW_MONTHS", tmp_path / "b"), monkeypatch.setattr(L, "FILES", tmp_path / "c")
    files = []
    for m in range(1, 7):
        rows = filler(m)
        if m <= 5:
            rows.append(row("GONE", m, 500 if m == 1 else 0, 0, zeroBalanceCode="1", actualPrincipalCollectedAmount="500.00" if m == 1 else "0", actualInterestCollectedAmount="0"))
        rows.append(row("OFF", m, 7000 if m == 1 else 0, 0, zeroBalanceCode="4" if m > 2 else None, chargedoffPrincipalAmount="7000.00" if m == 1 else "0", actualPrincipalCollectedAmount="0",
                        actualInterestCollectedAmount="0", recoveredAmount="900.00" if m == 4 else "0"))
        if m != 3:
            rows.append(row("SKIPS", m, 9000 - 100 * m, 8900 - 100 * m))
        files.append(monthly(m, rows))
    h, facts, listing, notes = L.line_up("made-up-2024-1", SALE, files)
    kept = L.worth_keeping(h)
    assert kept.sum() < h.present.sum()
    L.write(L.RAW_MONTHS, "made-up-2024-1", L.month_table(h, kept), months=True)
    L.write(L.RAW_LOANS, "made-up-2024-1", L.pa.table(facts))
    L.write(L.FILES, "made-up-2024-1", L.pa.Table.from_pylist(listing).replace_schema_metadata({"notes": L.json.dumps(notes)}))
    again = L.open_raw("made-up-2024-1")
    assert (again[0].present == h.present).all()
    a, b = R.work_out(h, facts, notes), R.work_out(*again)
    for i in range(3):
        assert a[i].to_pylist() == b[i].to_pylist()
    assert a[3] == b[3]


def test_a_charge_off_shown_again_and_cancelled_moves_no_money():
    """CarMax repeats the written-off amount in a later month, with an adjustment that cancels it."""
    got, notes = last_two("X", row("X", 1, 9000, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="9000.00", zeroBalanceCode="4"),
                          row("X", 2, 0, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="9000.00", otherPrincipalAdjustmentAmount="-9000.00", recoveredAmount="3000.00", zeroBalanceCode="4"))
    assert (got["total_principal"], got["total_chargeoff"], got["total_recovery"], got["total_adjustment"]) == (0, 900_000, 300_000, 0)
    assert notes["repeated_chargeoffs"] == 1 and abs(notes["unexplained_either_way"]) < 1e-9


def test_a_recovery_booked_again_as_payments_counts_once():
    """Santander: $5,000 comes in after the loss, then the loan returns with that money as principal and interest."""
    got, notes = last_two("X", row("X", 1, 9000, 0, actualPrincipalCollectedAmount="0", actualInterestCollectedAmount="0", chargedoffPrincipalAmount="9000.00", zeroBalanceCode="4"),
                          row("X", 2, 0, 0, actualPrincipalCollectedAmount="0", actualInterestCollectedAmount="0", recoveredAmount="5000.00", zeroBalanceCode="4"),
                          row("X", 3, 0, 4300, actualPrincipalCollectedAmount="4700.00", actualInterestCollectedAmount="300.00", otherPrincipalAdjustmentAmount="-9000.00"))
    assert (got["total_principal"], got["total_interest"], got["total_recovery"], got["total_chargeoff"]) == (470_000, 30_000, 0, 0)
    assert got["last_balance"] == 430_000 and notes["recoveries_booked_again_cents"] == 500_000 and abs(notes["unexplained_either_way"]) < 1e-9


def test_principal_paid_after_the_loss_reduces_the_loss():
    got, _ = last_two("X", row("X", 1, 9000, 0, actualPrincipalCollectedAmount="0", chargedoffPrincipalAmount="9000.00", zeroBalanceCode="4"),
                      row("X", 2, 0, 0, actualPrincipalCollectedAmount="800.00", chargedoffPrincipalAmount="-800.00", zeroBalanceCode="4"),
                      row("X", 3, 0, 0, actualPrincipalCollectedAmount="700.00", zeroBalanceCode="4"))
    assert (got["total_principal"], got["total_chargeoff"], got["ending"]) == (150_000, 750_000, R.CHARGED_OFF)


def test_a_balance_adjusted_away_with_no_code_was_bought_back():
    """Bridgecrest: the takeouts in its reports equal the adjustments that close loans in its files."""
    got, notes = last_two("X", row("X", 1, 9000, 8900), row("X", 2, 8900, 0, actualPrincipalCollectedAmount="0", otherPrincipalAdjustmentAmount="8900.00", zeroBalanceCode=None))
    assert (got["ending"], got["total_repurchase"], got["total_adjustment"]) == (R.REMOVED, 890_000, 0)
    assert abs(notes["unexplained_either_way"]) < 1e-9


def test_carvana_counted_each_sale_twice_until_the_end_of_2021():
    """Months 1 and 2 are November and December 2021, and month 3 is January 2022."""
    n, t = 1, 3
    values = {k: np.zeros((n, t), np.int32) for k in L.KEPT}
    values["recovery"][0], values["repo_proceeds"][0] = [8000_00, 0, 5000_00], [4000_00, 0, 5000_00]
    values["repo_proceeds"][0, 1] = 1000_00                              # December: the sale is only in its own column
    values["recovery"][0, 1] = 2100_00
    h = L.History(np.array([1]), [1, 2, 3], np.ones((n, t), bool), values)
    R.alike(h, np.array([9000_00]), "carvana", 2021 * 12 + 10)
    assert h.values["recovery"][0].tolist() == [4000_00, 1100_00, 5000_00]


def history(**columns):
    """One loan's months, or a row of them for each of several loans, with every column that is not given at zero."""
    n, t = np.atleast_2d(next(iter(columns.values()))).shape
    values = {k: np.zeros((n, t), np.int32) for k in L.KEPT}
    for k, x in columns.items():
        values[k][:] = x
    return L.History(np.arange(1, n + 1), list(range(1, t + 1)), np.ones((n, t), bool), values)


def test_an_adjustment_the_balance_never_followed_is_dropped():
    h = history(end_balance=[9000_00, 9000_00, 8800_00], adjustment=[0, 9000_00, 0], principal=[0, 0, 200_00])
    notes = R.alike(h, np.array([9000_00]), "drive")
    assert h.values["adjustment"][0].tolist() == [0, 0, 0] and notes["idle_adjustments_cents"] == 9000_00
    left = history(end_balance=[9000_00, 0], adjustment=[0, 9000_00])                                    # this one did follow
    assert R.alike(left, np.array([9000_00]), "drive")["idle_adjustments_cents"] == 0 and left.values["adjustment"][0, 1] == 9000_00


def test_carmax_left_interest_out_of_its_files_for_22_months():
    """From December 2023 to September 2025 about one loan in twenty shows principal paid and no interest. The reports have the interest."""
    december = 2023 * 12 + 11
    columns = dict(end_balance=[9000_00, 8900_00, 8900_00, 8700_00, 8600_00], principal=[0, 100_00, 0, 200_00, 100_00], interest=[90_00, 0, 0, 0, 85_00])
    opening, rate = np.array([9000_00]), np.array([0.12])
    h = history(**columns)
    notes = R.interest_left_out(h, opening, rate, "carmax", december - 1)                             # month 1 is November 2023
    assert h.values["interest"][0].tolist() == [90_00, 90_00, 0, 2 * 89_00, 85_00]                    # a missed month's interest comes with the next payment
    assert notes == {"interest_left_out_loans": 1, "interest_left_out_cents": 90_00 + 2 * 89_00}
    for lender, first in (("ford", december - 1), ("carmax", december + 22), ("carmax", december - 5)):
        h = history(**columns)
        assert R.interest_left_out(h, opening, rate, lender, first)["interest_left_out_cents"] == 0 and h.values["interest"][0].tolist() == columns["interest"], (lender, first)
    few = history(end_balance=[9000_00, 8995_00, 0], principal=[0, 5_00, 0], interest=[90_00, 0, 0], chargeoff=[0, 0, 8995_00])
    assert R.interest_left_out(few, opening, rate, "carmax", december)["interest_left_out_cents"] == 0      # a few dollars moved, or a loss: no payment


def test_bmws_early_payments_are_shown_twice_and_count_once():
    """Its adjustment column repeats the part of the principal paid early, and its balances lag a little behind."""
    columns = dict(end_balance=[900_00, 700_00], principal=[102_00, 197_00], adjustment=[40_00, 150_00])
    for lender, left in (("bmw", 0), ("ford", 190_00)):
        h, opening = history(**columns), np.array([1000_00])
        R.alike(h, opening, lender)
        assert h.values["adjustment"].sum() == left and h.values["principal"].sum() == 299_00
    h = history(end_balance=[900_00, 950_00], principal=[100_00, 0], adjustment=[0, -50_00])       # a payment taken back still comes off
    R.alike(h, np.array([1000_00]), "bmw")
    assert h.values["principal"].tolist() == [[100_00, -50_00]] and not h.values["adjustment"].any()


def test_a_loan_that_leaves_with_nothing_to_show_was_bought_back():
    """386 loans of BMW 2018-A go from a full balance to none, with code 99 and no payment."""
    ended = lambda **c: (h := history(**c), R.endings(h, np.array([9000_00]), np.array([0])))
    h, end = ended(end_balance=[8900_00, 0], principal=[100_00, 0], zero_code=[128, 128])
    assert end["ending"].tolist() == [R.REMOVED] and end["end_month"].tolist() == [2]
    R.cash(h, np.array([9000_00]), end)
    assert h.values["repurchase"].tolist() == [[0, 8900_00]]
    paid = ended(end_balance=[8900_00, 0], principal=[100_00, 8900_00], zero_code=[128, 128])[1]
    assert paid["ending"].tolist() == [R.PAID_OFF]
    coded = ended(end_balance=[8900_00, 0], principal=[100_00, 0], zero_code=[128, 2])[1]                   # the code says it was paid
    assert coded["ending"].tolist() == [R.PAID_OFF]


def test_what_is_missing_from_a_loss_is_what_the_car_sold_for():
    """BMW owes 9,000 on a loan, writes off 2,500 and never shows the 6,500 the car brought."""
    opening = np.array([9000_00])
    h = history(end_balance=[9000_00, 0], chargeoff=[0, 2500_00], zero_code=[128, 16])
    end = R.endings(h, opening, np.array([0]))
    assert R.sold_for(h, opening, end)["sold_before_the_loss_was_filed_cents"] == 6500_00
    assert h.values["principal"].tolist() == [[0, 6500_00]] and R.adds_up(h, opening)["unexplained_share"] == 0
    whole = history(end_balance=[9000_00, 0], chargeoff=[0, 9000_00], zero_code=[0, 16])
    assert R.sold_for(whole, opening, R.endings(whole, opening, np.array([0])))["sold_before_the_loss_was_filed_cents"] == 0


def test_a_loan_marked_as_bought_back_that_carries_on_never_left():
    opening = np.array([5600_00])
    h = history(end_balance=[0, 5000_00, 4800_00], adjustment=[5600_00, 0, 0], principal=[0, 300_00, 200_00], zero_code=[absee.BIT[3], 0, 0])
    notes = R.never_left(h, opening)
    assert notes == {"never_left": 1, "never_left_cents": 5600_00}
    assert h.values["end_balance"][0].tolist() == [5300_00, 5000_00, 4800_00]
    assert h.values["principal"][0].tolist() == [300_00, 300_00, 200_00]          # what was missing had been paid
    end = R.endings(h, opening, np.array([0]))
    R.cash(h, opening, end)
    assert end["ending"][0] == R.OPEN and h.values["repurchase"].sum() == 0
    assert R.adds_up(h, opening)["unexplained_either_way"] == 0
    stays = history(end_balance=[5000_00, 0, 0], adjustment=[600_00, 5000_00, 0], zero_code=[0, absee.BIT[3], absee.BIT[3]])
    assert R.never_left(stays, opening)["never_left"] == 0 and R.endings(stays, opening, np.array([0]))["ending"][0] == R.REMOVED


def test_a_payoff_that_bounced_is_not_the_end():
    opening = np.array([5000_00])
    still_open = history(end_balance=[0, 5000_00, 4900_00], principal=[5000_00, -5000_00, 100_00])
    assert R.endings(still_open, opening, np.array([0]))["ending"][0] == R.OPEN
    paid_later = history(end_balance=[0, 5000_00, 0, 0], principal=[5000_00, -5000_00, 5000_00, 0])
    got = R.endings(paid_later, opening, np.array([0]))
    assert (got["ending"][0], got["end_month"][0]) == (R.PAID_OFF, 3)


def test_a_loan_the_launch_file_left_out_takes_its_facts_from_the_first_month():
    late = row("NEW", 1, 5_000, 4_900, originalInterestRatePercentage="0.2100", currentDelinquencyStatus="12")
    launch = made_file([row(f"F{i}", 1, 10_100, 10_000, currentDelinquencyStatus="7") for i in range(1500)], SALE, "launch")
    files = [launch, monthly(1, [*filler(1, 1500), late]), monthly(2, [*filler(2, 1500), row("NEW", 2, 4_900, 4_800)])]
    loans, _, _, notes = assemble("made-up-2024-1", SALE, files)
    got = by_name(loans)
    assert notes["launch_used"] and notes["known_at_sale"] == pytest.approx(1500 / 1501) and len(got) == 1501
    assert (got["NEW"]["rate"], got["NEW"]["opening_balance"], got["NEW"]["days_late_0"], got["NEW"]["in_launch_file"]) == (210_000, 500_000, 0, False)
    assert (got["F3"]["rate"], got["F3"]["days_late_0"], got["F3"]["in_launch_file"]) == (180_000, 7, True)


def test_a_pool_brought_in_as_an_adjustment_opens_at_that_balance():
    """Exeter 2023-3 opened every loan at zero and added the pool as a negative adjustment."""
    pool = [row(f"F{i}", 1, 0, 9_900, actualPrincipalCollectedAmount="100.00", otherPrincipalAdjustmentAmount="-10000.00") for i in range(40)]
    gone = row("PAID", 1, 0, 0, actualPrincipalCollectedAmount="700.00", otherPrincipalAdjustmentAmount="-700.00", zeroBalanceCode="1")
    files = [monthly(1, [*pool, gone, row("OLD", 1, 900, 800)]), monthly(2, [row(f"F{i}", 2, 9_900, 9_800) for i in range(40)] + [row("OLD", 2, 800, 700)])]
    loans, _, pool_months, notes = R.work_out(*(lambda h, facts, listing, notes: (h, facts, notes))(*L.line_up("made-up-2024-1", SALE, files)))
    got = by_name(loans)
    assert notes["opening_balance"] == 40 * 1_000_000 + 70_000 + 90_000
    assert notes["brought_in"] == 41 and (got["F1"]["opening_balance"], got["PAID"]["opening_balance"], got["OLD"]["opening_balance"]) == (1_000_000, 70_000, 90_000)
    assert got["F1"]["total_adjustment"] == 0 and got["PAID"]["ending"] == R.PAID_OFF and abs(notes["unexplained_share"]) < 1e-9


class Shelf:
    """A made-up SEC server: some files are listed in a filing's folder and not served."""
    def __init__(self, served: dict[str, bytes], listed: list[str]):
        self.served, self.listed = served, listed

    def get(self, path, byte_range=None, **_):
        from types import SimpleNamespace
        name = path.rsplit("/", 1)[1]
        if name == "index.json":
            return SimpleNamespace(json=lambda: {"directory": {"item": [{"name": n, "size": "9"} for n in self.listed]}})
        if name not in self.served:
            raise L.NotFound(path)
        return SimpleNamespace(content=self.served[name], status_code=200, headers={})


def test_a_loan_file_that_is_listed_but_not_served_is_read_from_the_filings_text():
    xml = loan_xml(filler(1))
    text = b"<SEC-DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-102\n<FILENAME>loans.xml\n<TEXT>\n<XML>\n" + xml + b"\n</XML>\n</TEXT>\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-103\n<TEXT>words</TEXT>\n</DOCUMENT>\n"
    filing = {"accession": "0000000001-26-000001", "form": "ABS-EE", "filed": SALE, "cik": 1}
    got = L.fetch(Shelf({"0000000001-26-000001.txt": text}, ["loans.xml", "notes.xml"]), filing, facts=True)
    assert [(f.how, f.name, f.batch.rows) for f in got] == [("text", "0000000001-26-000001.txt", 40)]
    with pytest.raises(L.NotFound):
        L.fetch(TwoFilers({}, ["loans.xml"], home=1), filing, facts=True)


class TwoFilers(Shelf):
    """A filing made for companies 1 and 7 whose files are served under one of them only."""
    def __init__(self, served, listed, home):
        super().__init__(served, listed)
        self.home = home

    def get(self, path, byte_range=None, **more):
        from types import SimpleNamespace
        if path.endswith("-index.htm"):
            return SimpleNamespace(text='<a href="/cgi-bin/browse-edgar?action=getcompany&amp;CIK=0000000007">Assets LLC</a> <a href="?CIK=0000000001">Trust</a> <a href="?CIK=0000000007">again</a>')
        if not path.endswith("index.json") and f"/data/{self.home}/" not in path:
            raise L.NotFound(path)
        return super().get(path, byte_range, **more)


def test_a_filing_served_under_the_lenders_own_number_only_is_found_there():
    filing = {"accession": "0000000001-26-000001", "form": "ABS-EE", "filed": SALE, "cik": 1}
    shelf = TwoFilers({"loans.xml": loan_xml(filler(1))}, ["loans.xml"], home=7)
    assert L.other_filers(shelf, filing) == [7]
    assert [(f.how, f.name, f.batch.rows) for f in L.fetch(shelf, filing, facts=True)] == [("xml", "loans.xml", 40)]


def test_part_of_what_carmax_was_paid_sat_in_the_adjustment_column():
    """Until September 2021 a payoff of $18,104 could show $15,611 of principal and an adjustment for the rest. Its reports count both."""
    rows = lambda: history(end_balance=[[9000_00, 0], [9000_00, 8800_00], [9000_00, 9000_00]], principal=[[0, 7600_00], [0, 200_00], [0, 0]], adjustment=[[0, 1400_00], [0, 700_00], [0, 300_00]])
    opening = np.array([9000_00, 9000_00, 9000_00])
    h = rows()
    notes = R.alike(h, opening, "carmax")
    assert h.values["principal"][:, 1].tolist() == [9000_00, 200_00, 0] and not h.values["adjustment"].any()      # the balance never followed the other two
    assert notes["principal_in_adjustments_cents"] == 1400_00
    h = rows()
    assert R.alike(h, opening, "santander-drive")["principal_in_adjustments_cents"] == 0 and h.values["adjustment"][0, 1] == 1400_00     # there it is a loss a court ordered


def test_a_carmax_loan_paid_off_after_it_came_back_counts_all_of_it():
    """The part in the adjustment column counts on a loan that had been written off too, as long as the balance followed it."""
    h = history(end_balance=[[0, 1600_00]], principal=[[0, 200_00]], adjustment=[[0, 300_00]], chargeoff=[[2100_00, -2100_00]])
    R.alike(h, np.array([2100_00]), "carmax")
    assert h.values["principal"][0].tolist() == [0, 500_00] and not h.values["adjustment"].any()


def test_principal_that_carvana_books_and_cancels_on_a_written_off_loan_was_never_paid():
    """When it sells a loan it has already written off, the file shows the whole balance as principal and takes it away again."""
    rows = lambda: history(end_balance=[[0, 0, 0], [0, 0, 0]], chargeoff=[[5000_00, 0, 0], [5000_00, 0, 0]], principal=[[0, 5000_00, 0], [0, 40_00, 0]], adjustment=[[0, -5000_00, 0], [0, 0, 0]])
    h = rows()
    notes = R.alike(h, np.array([5000_00, 5000_00]), "carvana", 2023 * 12)
    assert h.values["principal"][:, 1].tolist() == [0, 40_00] and not h.values["adjustment"].any() and notes["principal_cancelled_cents"] == 5000_00
    h = rows()
    assert R.alike(h, np.array([5000_00, 5000_00]), "drive", 2023 * 12)["principal_cancelled_cents"] == 0 and h.values["principal"][0, 1] == 5000_00       # its reports count it
