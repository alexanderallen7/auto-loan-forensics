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
