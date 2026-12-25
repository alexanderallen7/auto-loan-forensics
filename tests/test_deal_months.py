import datetime as dt
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from alf.ingest import deal_months as D
from alf.ingest import rules as R

MARCH = 2024 * 12 + 2


def month(n, **facts):
    base = dict(period=MARCH + n, net_loss=None, cum_net_loss=None, cum_net_loss_share=None, pool_end=1000.0, charged_off=None, other_loss=None, recovered=None)
    return base | facts


def test_a_running_total_is_added_up_where_the_report_gives_none():
    rows = D.fill([month(0, net_loss=10.0), month(1, net_loss=-4.0), month(2, net_loss=6.0)])
    assert [r["cum_net_loss"] for r in rows] == [10.0, 6.0, 12.0] and rows[2]["cum_basis"] == "sum of the months"


def test_a_missing_month_stops_the_running_total():
    rows = D.fill([month(0, net_loss=10.0), month(2, net_loss=6.0)])
    assert rows[0]["cum_net_loss"] == 10.0 and rows[1]["cum_net_loss"] is None


def test_a_last_report_of_zeros_keeps_the_losses():
    rows = D.fill([month(0, net_loss=5000.0, cum_net_loss=5000.0),
                   month(1, net_loss=0.0, cum_net_loss=0.0, pool_end=0.0, charged_off=700.0, recovered=200.0)])
    assert rows[1]["cum_net_loss"] == 5500.0 and rows[1]["cum_basis"] == "last total plus the month"


def test_world_omnis_first_report_prints_only_the_closing_balance():
    first = D.fill([month(0, pool_end=None, pool_start=960.0, pool_original=1000.0)])[0]
    assert (first["pool_start"], first["pool_end"]) == (1000.0, 960.0)


def test_a_net_loss_printed_without_its_sign_gets_it_back():
    signed = lambda off, back, net: D._signed(month(0, charged_off=off, recovered=back, net_loss=net))["net_loss"]
    assert signed(37_118.40, 176_204.40, 139_086.00) == pytest.approx(-139_086.00)
    assert signed(500.0, 200.0, 300.0) == 300.0 and signed(100.0, 400.0, -300.0) == -300.0 and signed(None, 400.0, 300.0) == 300.0


def test_a_report_with_another_original_pool_belongs_to_another_deal():
    known = {MARCH: month(0, pool_original=1_997_343_293.47)}
    assert D._another_deal(month(1, pool_original=1_410_368_510.87), known)
    assert not D._another_deal(month(1, pool_original=1_997_343_293.47), known) and not D._another_deal(month(1, pool_original=None), known)


def filing(accession, form, filed, lines):
    return dict(deal="toyota-2019-a", cik=1, accession=accession, form=form, filed=filed, accepted=dt.datetime.combine(filed, dt.time(9)), period=None, kind="EX-99.1", name="r.htm", text="\n".join(lines))


def toyota(day, loss):
    return [f"for the Collection Period {day:%m}/01/{day:%Y} through {day:%m/%d/%Y}", "Receivables Pool Balance | 1,000,000.00 | 900,000.00 | 880,000.00", "Number of Contracts | 100 | 95 | 93",
            f"Gross Principal of Liquidated Receivables | {loss:,.2f}", f"Net Credit Losses | {loss:,.2f} | {loss:,.2f}"]


def test_a_corrected_report_can_come_a_year_later_and_replaces_the_first():
    march, april = dt.date(2024, 3, 31), dt.date(2024, 4, 30)
    documents = [filing("a", "10-D", dt.date(2024, 4, 20), toyota(march, 500)), filing("b", "10-D/A", dt.date(2025, 3, 1), toyota(march, 700)),
                 filing("c", "10-D/A", dt.date(2025, 3, 1), toyota(april, 10)), filing("d", "10-D", dt.date(2025, 3, 1), toyota(march, 900))]
    rows, unread = D.parse("toyota-2019-a", pa.Table.from_pylist(documents))
    assert [(r["accession"], r["charged_off"], r["times_filed"]) for r in rows] == [("b", 700.0, 2)]
    assert len(unread) == 2                                    # a correction of nothing, and a first report a year late


def test_a_report_with_last_months_dates_goes_to_the_month_it_covers():
    march = dt.date(2024, 3, 31)
    lines = lambda opened, closed: [toyota(march, 500)[0], f"Receivables Pool Balance | 1,000,000.00 | {opened:,.2f} | {closed:,.2f}", *toyota(march, 500)[2:]]
    documents = [filing(a, "10-D", dt.date(2024, m, 20), lines(*b)) for a, m, b in (("a", 4, (900_000, 880_000)), ("b", 5, (880_000, 850_000)), ("c", 6, (850_000, 820_000)))]
    rows, unread = D.parse("toyota-2019-a", pa.Table.from_pylist(documents))
    assert [(r["accession"], r["period_end"].isoformat(), r["pool_end"]) for r in rows] == [("a", "2024-03-31", 880_000.0), ("b", "2024-04-30", 850_000.0), ("c", "2024-05-31", 820_000.0)] and not unread


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """A deal of two months: what the loan files add up to, and what the reports say."""
    monkeypatch.setattr(D, "DEAL_MONTHS", tmp_path / "deal_months")
    monkeypatch.setattr(R, "POOL", tmp_path / "pool_months")

    def write(files, reports, loans=1000):
        for folder, rows, notes in ((R.POOL, files, {"loans": loans, "opening_balance": 100_000_000_00, "money_missing": 0.004}), (D.DEAL_MONTHS, reports, None)):
            folder.mkdir(exist_ok=True)
            t = pa.Table.from_pylist(rows)
            pq.write_table(t.replace_schema_metadata({"notes": json.dumps(notes)}) if notes else t, folder / "deal-2024-1.parquet")
        return D.reconcile("deal-2024-1")
    return write


def files(off, recovered, written=None):
    return [{"period": MARCH + i, "chargeoff": a * 100, "written_off": (written or off)[i] * 100, "recovery": b * 100, "end_balance": 0}
            for i, (a, b) in enumerate(zip(off, recovered))]


def reports(off, net, loans=1000):
    total, out = 0, []
    for i, (a, b) in enumerate(zip(off, net)):
        total += b
        out.append({"period": MARCH + i, "pool_original": 100e6, "loans_original": float(loans), "charged_off": float(a), "net_loss": float(b), "cum_net_loss": float(total), "pool_end": 0.0})
    return out


def test_a_deal_that_matches_its_reports_passes(stored):
    out = stored(files([600_000, 400_000], [100_000, 150_000]), reports([600_000, 401_000], [500_000, 260_000]))
    assert out["passes"] and out["charge_offs_ours"] == 1_000_000 and out["net_loss_theirs"] == 760_000


def test_a_missing_loan_file_month_is_caught(stored):
    out = stored(files([600_000, 0], [100_000, 0]), reports([600_000, 400_000], [500_000, 260_000]))
    assert not out["passes"] and out["charge_offs_pass"] is False


def test_net_loss_is_compared_at_the_last_month_that_prints_a_total(stored):
    told = reports([900, 700, 800], [600, 500, 650])
    told[2]["cum_net_loss"] = None
    got = stored(files([900, 700, 800], [300, 200, 799]), told)
    assert (got["net_loss_ours"], got["net_loss_theirs"], got["net_loss_through"]) == (1100, 1100, MARCH + 1) and got["passes"]


def test_adjustments_only_the_report_knows_are_kept_apart(stored):
    """Santander's running total before 2020 is lower than the sum of its months."""
    told = reports([900_000, 700_000], [600_000, 500_000])
    told[1]["cum_net_loss"] = 700_000.0
    got = stored(files([900_000, 700_000], [300_000, 200_000]), told)
    assert got["passes"] and got["net_loss_theirs"] == 1_100_000 and got["other_adjustments"] == -400_000


def test_the_wrong_pool_is_caught(stored):
    out = stored(files([600_000, 400_000], [100_000, 150_000]), reports([600_000, 400_000], [500_000, 250_000], loans=1359))
    assert not out["passes"] and out["loans_pass"] is False


def test_loans_gone_before_the_first_file_do_not_fail_a_deal(stored):
    """Exeter 2025-3's files list 104 fewer loans than its report, and the open loans match every month."""
    told, ours = reports([600_000, 400_000], [500_000, 250_000], loans=50_000), files([600_000, 400_000], [100_000, 150_000])
    for i, n in enumerate((49_600, 49_000)):
        told[i]["loans_end"], ours[i]["open_loans"] = float(n), n
    got = stored(ours, told, loans=49_850)
    assert got["passes"] and got["loans_gone_early"] == 150 and (got["loans_ours"], got["loans_theirs"]) == (49_600, 49_600)
    ours[0]["open_loans"] = 49_550                                                         # some of the open ones are missing too
    assert not stored(ours, told, loans=49_850)["passes"]
    ours[0]["open_loans"] = 49_600
    assert not stored(ours, told, loans=49_000)["passes"]                                  # 2% short is not a few early payoffs


def test_a_prospectus_for_a_larger_pool_is_not_the_deals_loan_count(stored):
    """Nissan 2018-C's prospectus describes a pool cut a month before the one that was sold."""
    told, ours = reports([600_000, 400_000], [500_000, 250_000]), files([600_000, 400_000], [100_000, 150_000])
    for i, n in enumerate((49_600, 49_000)):
        told[i] |= {"loans_original": None, "loans_end": float(n)}
        ours[i]["open_loans"] = n
    stored(ours, told, loans=50_000)
    assert D.reconcile("deal-2024-1", 51_500, 104e6)["passes"] and not D.reconcile("deal-2024-1", 51_500, 100e6)["passes"]
    ours[0]["open_loans"] = 49_000
    stored(ours, told, loans=50_000)
    assert not D.reconcile("deal-2024-1", 51_500, 104e6)["passes"]


def test_returned_loans_may_be_counted_either_way(stored):
    """Santander reports a charge-off and takes it back on another line. CarMax nets the two."""
    took_back = files([5_000_000, 3_000_000], [0, 0], written=[5_000_000, 3_400_000])
    assert stored(took_back, reports([5_000_000, 3_400_000], [5_000_000, 3_000_000]))["passes"]
    assert stored(took_back, reports([5_000_000, 3_000_000], [5_000_000, 3_000_000]))["passes"]


def test_a_filing_counts_from_the_day_it_was_accepted():
    assert D.period_of(dt.date(2024, 3, 31)) == MARCH


def test_what_most_reports_say_beats_the_first_one():
    rows = [{"loans_original": n} for n in (89894.0, None, 65216.0, 65216.0)]
    assert D.usual(rows, "loans_original") == 65216.0 and D.usual([{"loans_original": None}], "loans_original") is None


def test_a_first_report_that_charges_two_months_does_not_double_the_fee():
    fees = lambda start, *x: [{"servicing_fee": f, "period_start": start, "period_end": dt.date(2026, 11, 30)} for f in x]
    two, one = dt.date(2026, 10, 1), dt.date(2026, 11, 1)
    assert D.yearly_fee(fees(two, 0.02)) == 0.01 and D.yearly_fee(fees(two, 0.02, 0.01)) == 0.01      # Honda 2026-4, Toyota 2026-D
    assert D.yearly_fee(fees(one, 0.03)) == 0.03 and D.yearly_fee(fees(two, None, None)) is None and D.yearly_fee([]) is None


def test_costs_the_reports_print_are_added_back_before_comparing(stored, monkeypatch):
    """The loan files show recoveries before costs, and the reports show them after."""
    told = reports([900_000, 700_000], [650_000, 520_000])                 # 300,000 and 200,000 came back, less 50,000 and 20,000
    for row, cost in zip(told, (50_000.0, 20_000.0)):
        row["recovery_costs"] = cost
    after_costs = stored(files([900_000, 700_000], [300_000, 200_000]), told)
    assert (after_costs["net_loss_ours"], after_costs["net_loss_theirs"]) == (1_100_000, 1_170_000)
    monkeypatch.setattr(D, "RECOVERIES_BEFORE_COSTS", {"deal"})
    got = D.reconcile("deal-2024-1")
    assert got["passes"] and got["net_loss_ours"] == got["net_loss_theirs"] == 1_100_000 and got["recovery_costs"] == 70_000


def test_the_loan_count_may_match_the_first_report_most_reports_or_the_prospectus():
    drive, carvana = [{"loans_original": n} for n in (89894.0, None, 65216.0, 65216.0)], [{"loans_original": n} for n in (25052.0, 24150.0, 24150.0)]
    assert D.loan_count(65216, drive, None) == 65216.0 and D.loan_count(25052, carvana, None) == 25052.0
    assert D.loan_count(24000, carvana, 24010) == 24010.0 and D.loan_count(5, [{"loans_original": None}], None) is None


def test_what_came_in_is_held_against_the_reports(stored):
    """The first report here covers two months of loan files. A month without a line on either side is left out."""
    came = lambda n, interest: {"period": MARCH + n, "chargeoff": 0, "written_off": 0, "recovery": 5_00, "end_balance": 0, "interest": interest * 100, "principal": 900_00, "repurchase": 10_00}
    told = lambda n, **line: reports([0] * (n + 1), [0] * (n + 1))[n] | line
    loans = [came(0, 70), came(1, 60), came(2, 50), came(3, 40)]
    got = stored(loans, [told(1, interest=131.0), told(2, interest=None), told(3, interest=40.0)])
    assert (got["came_in"], got["came_in_ours"], got["came_in_theirs"]) == ("interest", 170, 171) and got["passes"]
    got = stored(loans, [told(1, interest=None, collected=1960.0), told(2, interest=None, collected=970.0)])
    assert (got["came_in"], got["came_in_ours"], got["came_in_theirs"]) == ("collected", 1960 + 965, 2930)
    assert stored(loans, [told(1), told(2)])["came_in"] is None


def test_principal_is_held_against_the_reports_as_well(stored):
    """A balance can fall by the right amount while part of the money sits in a column nothing counts. CarMax's files did that."""
    paid = lambda n, principal: {"period": MARCH + n, "chargeoff": 0, "written_off": 0, "recovery": 0, "end_balance": 0, "interest": 0, "principal": principal * 100, "repurchase": 10_00}
    told = lambda n, **line: reports([0] * (n + 1), [0] * (n + 1))[n] | line
    got = stored([paid(0, 700), paid(1, 600), paid(2, 500), paid(3, 400)], [told(1, principal=1350.0), told(2, principal=None), told(3, principal=400.0)])
    assert (got["principal_ours"], got["principal_theirs"]) == (1700, 1750) and got["passes"]
    assert stored([paid(0, 700)], [told(0)])["principal_theirs"] == 0


def test_the_share_of_a_pool_with_nothing_to_show_for_it_is_passed_on(stored):
    assert stored(files([0], [0]), reports([0], [0]))["money_missing"] == 0.004
