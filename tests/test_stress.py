"""How far the answers move when one lender is left out, or when a part of the loss forecast is off by a set amount."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from alf.results import Results
from alf.risk import score as S, stress as X
from test_evidence import made_up_board


def test_more_charge_offs_and_faster_payoffs_worked_by_hand():
    """One loan that owes the same all along. 10% a period is charged off and 20% pays off."""
    off, paid, planned = np.full((1, 3), 0.1, np.float32), np.full((1, 3), 0.2, np.float32), np.ones((1, 3), np.float32)
    got = X.ratios(off, paid, planned)
    left = lambda a, b: a * np.cumsum((1 - a - b) ** np.arange(3))
    base = left(0.1, 0.2)
    assert got["charge_offs_up"] == pytest.approx(left(0.11, 0.2) / base, rel=1e-5) and got["charge_offs_up"][0] == pytest.approx(1.1, rel=1e-5)
    assert got["payoffs_up"] == pytest.approx(left(0.1, 0.24) / base, rel=1e-5) and got["payoffs_down"] == pytest.approx(left(0.1, 0.16) / base, rel=1e-5)
    assert got["payoffs_up"][0] == pytest.approx(1) and got["payoffs_up"][2] < 1 < got["payoffs_down"][2]
    assert got["recoveries_up"] == pytest.approx(np.ones(3))                             # the balance charged off is the same


def test_recoveries_change_what_is_lost_and_not_what_is_charged_off():
    """At 40% recovered, 5 points more takes net losses from 60 cents to 55 of each dollar charged off."""
    assert X.changed(0.06, 1.0, 0.4, "recoveries_up") == pytest.approx(0.055) and X.changed(0.06, 1.0, 0.4, "recoveries_down") == pytest.approx(0.065)
    assert X.changed(0.06, 1.08, 0.4, "charge_offs_up") == pytest.approx(0.0648)
    assert X.changed(0.06, 1.0, 0.98, "recoveries_up") == 0                                  # nothing can be recovered twice


def test_each_lender_is_left_out_in_turn():
    lender = np.array(["a", "a", "b", "c"])
    got = X.leave_one_out(lender, lambda keep: float(np.array([1.0, 1.0, 5.0, 0.0])[keep].mean()))
    assert got == {"a": 2.5, "b": pytest.approx(2 / 3), "c": pytest.approx(7 / 3)}


def test_the_smallest_and_largest_answers_are_registered_with_the_lender_left_out(tmp_path):
    res = Results(tmp_path / "r.json")
    out = X.spread(res, "auc_gap", {"a": 0.012, "b": 0.0141, "c": 0.0118}, {"a": "Lender A", "b": "Lender B", "c": "Lender C"}, lambda x: f"{x:.3f}", "a gap")
    assert (out["low"], out["low_without"], out["high"], out["high_without"], out["same_side"]) == (0.0118, "Lender C", 0.0141, "Lender B", True)
    assert res.text("stress.without_one.auc_gap.low") == "0.012" and res.text("stress.without_one.auc_gap.high_without") == "Lender B"


def test_a_changed_forecast_is_scored_against_what_happened(tmp_path):
    res = Results(tmp_path / "r.json")
    rows = pd.DataFrame({"deal": ["x", "y"], "target": "24", "actual": [0.05, 0.08], "d": [0.06, 0.07], "kept_back": [0.4, 0.5]})
    ratio = {"x": {k: np.full(12, 1.1 if k == "charge_offs_up" else 1.0) for k in X.CHANGES}, "y": {k: np.full(12, 1.1 if k == "charge_offs_up" else 1.0) for k in X.CHANGES}}
    out = X.score_changes(res, rows, ratio, "24", 24)
    assert out["charge_offs_up"]["moves"] == pytest.approx(0.0065) and out["charge_offs_up"]["error"] == pytest.approx((0.016 + 0.003) / 2)
    assert out["payoffs_up"]["moves"] == 0 and res.text("stress.24.charge_offs_up.moves") == "0.65 points"


def test_past_half_years_are_held_against_the_limits(tmp_path):
    """Three half-years of sale. 30 charge-offs against 20 expected and 5 against 10 are outside 0.75 to 1.33, and 11 against 10 is inside."""
    res = Results(tmp_path / "r.json")
    half = np.array(["2020 1", "2020 1", "2020 2", "2021 1"])
    out = X.watch(res, half, bad=np.array([10, 20, 11, 5]), expected=np.array([12.0, 8.0, 10.0, 10.0]), auc=np.array([0.8, 0.7, 0.72, np.nan]))
    assert out["ratios"] == {"2020 1": pytest.approx(1.5), "2020 2": pytest.approx(1.1), "2021 1": pytest.approx(0.5)}
    assert res.value("stress.watch.tripped") == 2 and res.value("stress.watch.half_years") == 3
    assert res.value("stress.watch.auc_tripped") == 1                                   # 0.75 is on the limit, 0.72 is under it, and one has no AUC
    assert [res.text(f"stress.watch.{k}") for k in ("auc", "ratio_low", "ratio_high", "range")] == ["0.75", "0.75", "1.33", "60%"]


def scored(board, model: int) -> pd.DataFrame:
    """One model's scores as the study stores them, in another order than the board's, with the ones on unsubsidized loans between them."""
    at = range(len(board.deals) - 1, -1, -1)
    return pd.DataFrame([{"deal": board.deals.deal[i], "horizon": 24, "part": part, "loans": board.loans[i] // (1 if part == "all" else 2), "bad": board.bad[i], "auc": board.auc[model, i], "log_loss": board.log_loss[model, i],
                          "brier": board.brier[model, i], "expected": board.expected[model, i], "hist_bad": board.hist_bad[model, i], "hist_good": board.hist_good[model, i],
                          "hist_sum": board.hist_sum[model, i]} for i in at for part in ("all", "unsubsidized")])


def test_a_model_added_to_the_board_is_scored_on_the_same_loans():
    b, _ = made_up_board()
    more = X.with_model(b, "again", scored(b, 1))
    assert more.models == ["good", "poor", "again"] and more.auc[2] == pytest.approx(b.auc[1]) and more.log_loss[2] == pytest.approx(b.log_loss[1])
    off = scored(b, 1)
    off.loc[0, "loans"] += 1
    with pytest.raises(AssertionError, match="other loans"):
        X.with_model(b, "again", off)


def test_the_two_inputs_left_out_are_measured_by_adding_them_back(tmp_path):
    """Adding back what changes nothing gains nothing, and boosting keeps the lead it had."""
    res, (b, _) = Results(tmp_path / "r.json"), made_up_board()
    b.models = ["boosted", "scorecard"]
    out = X.every_input(res, X.with_model(b, "every_input", scored(b, 1)), draws=200)
    assert out["gain"] == pytest.approx(0) and res.text("stress.every_input.24.gain") == "+0.0000"
    assert out["boosted_auc"] == pytest.approx(b.auc[0].mean() - b.auc[1].mean()) and out["boosted_auc_low"] < out["boosted_auc"] < out["boosted_auc_high"]
    assert out["still_better"] is True and res.text("stress.every_input.24.auc") == f"{b.auc[1].mean():.3f}"
    same = X.every_input(Results(tmp_path / "s.json"), X.with_model(b, "every_input", scored(b, 0)), draws=200)
    assert same["still_better"] is False                                                 # a scorecard as good as boosting takes the lead away
