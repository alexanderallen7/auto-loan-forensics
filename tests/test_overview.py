"""How old the loans were when their deal began, and how many of them had been in an earlier deal."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from alf import overview
from alf.groups import RATE_NAMES
from alf.ingest import rules as R
from alf.results import Results

JAN_2020 = 2020 * 12


def loan(made: int, rate: float, amount: int, subvented: int = 1, left: float = 0.9) -> dict:
    return dict(made_month=made, amount=amount * 100, term=60, rate=round(rate * 1e6), score=700, vehicle_value=20_000_00, model_year=2019, subvented=subvented, opening_balance=round(amount * 100 * left))


@pytest.fixture
def deals(tmp_path, monkeypatch) -> pd.DataFrame:
    """The second deal takes over a loan of the first. The third is too young to judge."""
    monkeypatch.setattr(R, "LOANS", tmp_path)
    moved = loan(JAN_2020, 0.03, 15_000)
    pools = {"a-2020-1": [moved, loan(JAN_2020 + 2, 0.15, 9_000), loan(JAN_2020 - 20, 0.03, 12_000, subvented=2), loan(JAN_2020, 0.03, 11_000, left=0)],
             "b-2022-1": [{**moved, "opening_balance": 5_000_00}, loan(JAN_2020 + 23, 0.29, 14_000)],
             "c-2026-1": [loan(JAN_2020 + 70, 0.29, 16_000)]}
    for name, rows in pools.items():
        pd.DataFrame(rows).to_parquet(tmp_path / f"{name}.parquet")
    return pd.DataFrame([dict(deal=n, sold=c + dt.timedelta(days=30), cutoff=c, age=a, ended=False, reconciles=True, loans=len(pools[n]))
                         for n, c, a in (("b-2022-1", dt.date(2021, 12, 31), 40), ("a-2020-1", dt.date(2020, 3, 31), 60), ("c-2026-1", dt.date(2025, 11, 30), 9))])


def test_a_trusts_name_reads_the_same_however_it_was_typed_into_the_filing():
    assert overview.trust_name("ALLY AUTO RECEIVABLES TRUST 2025- 1") == "Ally Auto Receivables Trust 2025-1"
    assert overview.trust_name("WORLD OMNI AUTO RECEIVABLES TRUST 2018-C") == "World Omni Auto Receivables Trust 2018-C"
    for fine in ("BMW Vehicle Owner Trust 2022-A", "CarMax Auto Owner Trust 2021-4", "USAA Auto Owner Trust 2019-1", "GM Financial Consumer Automobile Receivables Trust 2019-2"):
        assert overview.trust_name(fine) == fine


def test_what_a_lender_put_into_a_deal_is_added_up_by_kind():
    """Honda's yield supplement accounts were filled at the sale, so they are not the lender stepping in later."""
    paid = pd.DataFrame([("e-2022-2", 13, "lender", "cash", 5.0, "2023-03-30"), ("e-2022-2", 53, "lender", "cash", 16.0, "2026-09-15"), ("e-2022-2", 11, "lender", "fee", 4.0, None),
                         ("e-2022-1", 13, "lender", "fee", 3.0, None), ("h-2020-1", 5, "account", "cash", 9.0, None)], columns=["deal", "month", "source", "what", "amount", "paid_on"])
    assert overview.stepped_in(paid) == {"e-2022-2": {"cash": 21.0, "years": [2023, 2026], "fees": 4.0}, "e-2022-1": {"cash": 0.0, "years": [], "fees": 3.0}}


def test_how_much_of_a_charged_off_balance_came_back():
    """The same loan at two lenders: $100 owed, and the car sold for $60. One writes off 100 and recovers 60, the other books the
    sale as principal and writes off 40. A report that prints only what is left after recoveries gives no answer."""
    assert overview.came_back(charged_off=100, recovered=60, sold_first=0) == overview.came_back(charged_off=40, recovered=0, sold_first=60) == pytest.approx(0.6)
    assert overview.came_back(charged_off=0, recovered=0, sold_first=60) is None


def test_loans_bought_back_while_late_are_added_up_for_each_deal(tmp_path, monkeypatch):
    """Two rate bands and three months. Month zero is the cutoff, before anything can be bought. Under 30 loans, neither the count nor the money is given."""
    monkeypatch.setattr(overview.cubes, "OUT", tmp_path)
    (tmp_path / "cash_rate_score").mkdir()
    rows = [(0, 0, 0, 0), (4, 500_000_00, 25, 40_00), (5, 300_000_00, 15, 10_00)]
    pd.DataFrame(rows, columns=["month", "bought_late", "bought_late_loans", "sold_first"]).to_parquet(tmp_path / "cash_rate_score" / "s-2022-1.parquet")
    assert overview.set_aside("s-2022-1") == {"late": 800_000.0, "late_loans": 40, "sold_first": 50.0}
    pd.DataFrame(rows[:2], columns=["month", "bought_late", "bought_late_loans", "sold_first"]).to_parquet(tmp_path / "cash_rate_score" / "s-2022-2.parquet")
    assert overview.set_aside("s-2022-2") == {"late": None, "late_loans": None, "sold_first": 40.0}               # too few loans to show what they cost
    pd.DataFrame([(1, 0, 0, 0)], columns=["month", "bought_late", "bought_late_loans", "sold_first"]).to_parquet(tmp_path / "cash_rate_score" / "s-2022-3.parquet")
    assert overview.set_aside("s-2022-3") == {"late": 0.0, "late_loans": None, "sold_first": 0.0}


def test_a_loan_is_counted_once_however_many_deals_it_was_in(deals, tmp_path):
    res = Results(tmp_path / "r.json")
    overview.before_the_deal(res, deals)
    assert res.value("data.loans_again") == 1 and res.value("data.loans_different") == 7 - 1
    assert res.value("data.judged.loans_again") == 1 and res.value("data.judged.loans_different") == 4 - 1


def test_loans_were_some_months_old_when_their_deal_began(deals, tmp_path):
    """By balance, as the returns are. Only loans without a subsidized rate, in deals old enough to judge: $13,500 at 2 months and
    $8,100 at 0 in the first deal, $5,000 at 23 months and $12,600 at 0 in the second."""
    res = Results(tmp_path / "r.json")
    overview.before_the_deal(res, deals)
    whole = 13_500 + 8_100 + 5_000 + 12_600
    assert res.value("data.judged.months_old") == pytest.approx((13_500 * 2 + 5_000 * 23) / whole) and res.value("data.judged.six_months_share") == pytest.approx(5_000 / whole)
    assert res.value("data.judged.months_old.under_4%") == pytest.approx((13_500 * 2 + 5_000 * 23) / 18_500) and res.value("data.judged.months_old.28%_and_up") == 0
    assert "data.judged.months_old." + overview.slug(RATE_NAMES[8]) not in res.entries
