"""The checks that trace a ranking that looks too good (docs/plan.md, section 10)."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score

from alf.risk import frame as F, trace as T

SOLD = dt.date(2022, 2, 18)


def test_the_auc_inside_a_cell_only_compares_loans_in_it():
    rng = np.random.default_rng(3)
    cell, risk = np.repeat([0, 1], 400), rng.random(800)
    bad = rng.random(800) < np.where(cell == 1, 0.5, 0.05) * (0.5 + risk)
    risk += 10 * cell                                              # knowing the cell ranks loans well by itself
    alone = [roc_auc_score(bad[cell == c], risk[cell == c]) for c in (0, 1)]
    pairs = [bad[cell == c].sum() * (~bad[cell == c]).sum() for c in (0, 1)]
    assert T.inside(bad, risk, cell) == pytest.approx(np.average(alone, weights=pairs)) and T.inside(bad, risk, cell) < roc_auc_score(bad, risk) - 0.05
    assert np.isnan(T.inside(np.zeros(5, bool), np.arange(5.0), np.zeros(5)))


class Late:
    """A model that looks at nothing but days late. A blank gets the average chance."""
    def chances(self, x, periods):
        late = x[:, T.AT["days_late"]]
        off = np.where(np.isnan(late), 0.02, 0.01 + late / 1000).astype(np.float32)
        return np.repeat(off[:, None], periods, 1), np.full((len(x), periods), 0.05, np.float32)


def test_a_hidden_input_cannot_rank_the_loans():
    x = np.zeros((3, len(F.FEATURES)))
    x[:, T.AT["days_late"]] = [0, 20, 45]
    loans = SimpleNamespace(x=x)
    seen, hidden = T.risk_by(Late(), loans), T.risk_by(Late(), loans, ("days_late",))
    assert (np.diff(seen) > 0).all() and np.ptp(hidden) == 0 and x[2, T.AT["days_late"]] == 45      # the loans themselves are left as they were


@pytest.mark.parametrize("files, known", [
    ([("launch, used", dt.date(2022, 2, 10), 24265), ("month", dt.date(2022, 3, 15), 24266)], True),
    ([("launch, used", dt.date(2022, 3, 1), 24265), ("month", dt.date(2022, 3, 15), 24266)], False),
    ([("launch, not used", dt.date(2022, 2, 10), 24265), ("month", dt.date(2022, 3, 15), 24266)], False),
    ([("month", dt.date(2022, 2, 15), 24265), ("month", dt.date(2022, 3, 15), 24266)], True),
], ids=["put up before the sale", "put up after it", "put up before it and not used", "a first month filed before the sale"])
def test_inputs_have_to_come_from_a_file_that_was_public_at_the_sale(tmp_path, monkeypatch, files, known):
    monkeypatch.setattr(T.L, "FILES", tmp_path)
    pd.DataFrame(files, columns=["role", "filed", "period"]).to_parquet(tmp_path / "d.parquet")
    assert T.filed_by_the_sale(SimpleNamespace(deal="d", sold=SOLD)) is known


def test_what_the_trace_hides_are_real_inputs():
    assert set(T.MOVING) <= set(F.FEATURES) and [w[1:] for w in T.WHEN] == [(0, 6), (6, 12), (12, 24)] and T.WHEN[-1][2] == T.HORIZON
