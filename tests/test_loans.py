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


def assemble(deal: str, sale: dt.date, files: list[L.File], cutoff: dt.date | None = None):
    """A deal's files through both steps: lined up as filed, then made alike."""
    h, facts, listing, notes = L.line_up(deal, sale, files, cutoff)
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
    assert got["LATE"]["ending"] == R.UNEXPLAINED                 # 75 days late, then gone: not called a payoff
    assert got["BIG"]["ending"] == R.UNEXPLAINED                  # one payment could not have cleared it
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
        assert gone["opening_balance"] == 1_000_000 and gone["last_month"] == 0


def test_an_amended_month_replaces_the_first_version():
    wrong = monthly(2, [row(f"F{i}", 2, 9_900, 5_000) for i in range(40)])
    right = monthly(2, filler(2), late=5, accession="m2a")
    loans, months, listing, _ = assemble("made-up-2024-1", SALE, [monthly(1, filler(1)), wrong, right])
    assert set(months.filter(months["month"].to_numpy() == 2)["balance"].to_pylist()) == {980_000}
    assert {r["accession"]: r["role"] for r in listing} == {"m1": "month", "m2": "replaced", "m2a": "month"}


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


def test_a_loan_in_no_monthly_file_is_never_open():
    launch = made_file([row(f"F{i}", 0, 10_100, 10_000) for i in range(41)], SALE - dt.timedelta(days=1), "p")
    loans, *_ = assemble("made-up-2024-1", SALE, [launch, monthly(1, filler(1)), monthly(2, filler(2))])
    assert by_name(loans)["F40"]["ending"] == R.UNEXPLAINED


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
    """One loan's months, with every column that is not given at zero."""
    t = len(next(iter(columns.values())))
    values = {k: np.zeros((1, t), np.int32) for k in L.KEPT}
    for k, x in columns.items():
        values[k][0] = x
    return L.History(np.array([1]), list(range(1, t + 1)), np.ones((1, t), bool), values)


def test_an_adjustment_the_balance_never_followed_is_dropped():
    h = history(end_balance=[9000_00, 9000_00, 8800_00], adjustment=[0, 9000_00, 0], principal=[0, 0, 200_00])
    notes = R.alike(h, np.array([9000_00]), "drive")
    assert h.values["adjustment"][0].tolist() == [0, 0, 0] and notes["idle_adjustments_cents"] == 9000_00
    left = history(end_balance=[9000_00, 0], adjustment=[0, 9000_00])                                    # this one did follow
    assert R.alike(left, np.array([9000_00]), "drive")["idle_adjustments_cents"] == 0 and left.values["adjustment"][0, 1] == 9000_00


def test_a_loan_marked_as_bought_back_that_carries_on_never_left():
    opening = np.array([5600_00])
    h = history(end_balance=[0, 5000_00, 4800_00], adjustment=[5600_00, 0, 0], principal=[0, 300_00, 200_00], zero_code=[absee.BIT[3], 0, 0])
    notes = R.never_left(h, opening)
    assert notes == {"never_left": 1, "never_left_cents": 5600_00}
    assert h.values["end_balance"][0].tolist() == [5300_00, 5000_00, 4800_00]
    assert h.values["principal"][0].tolist() == [300_00, 300_00, 200_00]          # what was missing had been paid
    end = R.endings(h, opening, np.array([200_00]))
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
