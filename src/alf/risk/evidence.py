"""What the test scores add up to: every table of question 2, with its intervals (docs/plan.md, section 8)."""
from __future__ import annotations

import json
from dataclasses import dataclass

import lightgbm as lgb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .. import config, cubes, pricing
from ..groups import RATE_NAMES, SCORE_NAMES
from ..results import Results, fmt_big, fmt_int, fmt_num, fmt_pct, fmt_points, fmt_usd, slug
from . import frame as F
from . import score as S
from . import study
from .frame import AT, FEATURES
from .study import MODELS

LABELS = {"score": "Credit score", "rate": "Interest rate", "amount": "Amount borrowed", "term": "Length of the loan", "since_made": "Months since the loan was made",
          "left_share": "Share of the loan still owed", "pti": "Payment as a share of income", "ltv": "Loan as a share of the car's value", "vehicle_value": "Value of the car",
          "used": "New or used", "vehicle_age": "Age of the car", "co_borrower": "Co-borrower", "income_check": "Income check", "job_check": "Job check",
          "state": "State", "days_late": "Days late at the cutoff", "months_left": "Months left to pay", "subsidized": "Subsidized rate", "vehicle_type": "Type of vehicle",
          "lender": "Lender", "period": "Time since the cutoff"}
PER = 10_000                                      # dollars of balance at cutoff that the dollar figures are shown for


@dataclass
class Board:
    """Scores of every model on every test deal at one horizon. The first axis is the model."""
    horizon: int
    models: list[str]
    deals: pd.DataFrame                           # deal, sold, lender, credit group ...
    loans: np.ndarray
    bad: np.ndarray
    auc: np.ndarray                               # model, deal
    log_loss: np.ndarray
    brier: np.ndarray
    expected: np.ndarray
    hist_bad: np.ndarray                          # model, deal, bin
    hist_good: np.ndarray
    hist_sum: np.ndarray

    def take(self, at: np.ndarray) -> "Board":
        cut = lambda x: x[:, at]
        return Board(self.horizon, self.models, self.deals[at].reset_index(drop=True), self.loans[at], self.bad[at], cut(self.auc), cut(self.log_loss), cut(self.brier),
                     cut(self.expected), cut(self.hist_bad), cut(self.hist_good), cut(self.hist_sum))


def board(horizon: int, deals: pd.DataFrame) -> Board:
    rows = pd.concat([pq.read_table(p, filters=[("horizon", "=", horizon)]).to_pandas() for p in sorted(study.OUT.glob("scores_*.parquet"))], ignore_index=True)
    info = deals.set_index("deal")
    names = [d for d in info.index[info.reconciles] if d in set(rows.deal)]
    at = {(r.model, r.deal): i for i, r in enumerate(rows[["model", "deal"]].itertuples())}
    order = np.array([[at[m, d] for d in names] for m in MODELS])
    wide = lambda c: rows[c].to_numpy()[order]
    stack = lambda c: np.stack([np.stack([rows[c].iat[i] for i in line]) for line in order]).astype(np.float32)
    return Board(horizon, list(MODELS), info.loc[names].reset_index(), wide("loans")[0], wide("bad")[0], wide("auc").astype(float), wide("log_loss").astype(float),
                 wide("brier").astype(float), wide("expected").astype(float), stack("hist_bad"), stack("hist_good"), stack("hist_sum"))


def metrics(b: Board, weights: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """Each score for each model, (model, draw). Without weights, one draw of the deals as they are."""
    w = np.ones((1, len(b.deals))) if weights is None else np.atleast_2d(weights).astype(float)
    known = np.isfinite(b.auc)
    with np.errstate(invalid="ignore", divide="ignore"):
        return {"auc": np.nan_to_num(b.auc) @ w.T / (known @ w.T), "pooled_auc": np.stack([S.pooled_auc(w @ x, w @ y) for x, y in zip(b.hist_bad, b.hist_good)]),
                "log_loss": b.log_loss @ w.T / (w @ b.loans), "brier": b.brier @ w.T / (w @ b.loans), "expected": b.expected @ w.T / (w @ b.loans),
                "actual": np.repeat((w @ b.bad / (w @ b.loans))[None], len(b.models), 0)}


METRICS = {"auc": ("AUC inside each deal, averaged over deals", 3), "pooled_auc": ("AUC over all test loans together", 3), "log_loss": ("log loss", 4),
           "brier": ("Brier score", 4), "expected": ("share predicted to be charged off", None)}
PAIRS = (("boosted", "scorecard"), ("rate", "score"), ("scorecard", "rate"), ("scorecard", "score"), ("boosted", "rate"), ("boosted", "boosted_no_rate"), ("scorecard", "scorecard_no_rate"), ("boosted_no_rate", "rate"))


def compare(res: Results, deals: pd.DataFrame, draws: int = config.RETURN_DRAWS) -> dict:
    """The models side by side, the differences that matter, calibration, and the rule fixed in advance."""
    out, passed = {}, []
    for horizon in config.HORIZONS:
        b = board(horizon, deals)
        key = f"model.{horizon}"
        add = lambda k, v, t, note="": res.add(f"{key}.{k}", v, t, "risk.evidence.compare", note)
        w = pricing.redraws(np.zeros(len(b.deals)), draws, config.SEED + horizon)
        now, redrawn = metrics(b), metrics(b, w)
        add("deals", len(b.deals), fmt_int(len(b.deals)), "test deals"), add("loans", int(b.loans.sum()), fmt_int(b.loans.sum()), "test loans")
        add("charge_offs", int(b.bad.sum()), fmt_int(b.bad.sum()), "charged off by then"), add("actual", float(now["actual"][0, 0]), fmt_pct(now["actual"][0, 0], 2), "share of test loans charged off")
        table = []
        for i, m in enumerate(b.models):
            row = {"model": m, "label": MODELS[m]}
            for name, (note, digits) in METRICS.items():
                show = (lambda v: fmt_pct(v, 2)) if digits is None else (lambda v, d=digits: fmt_num(v, d))
                low, high = pricing.interval(redrawn[name][i])
                row |= {name: float(now[name][i, 0]), f"{name}_low": float(low), f"{name}_high": float(high)}
                for part in ("", "_low", "_high"):
                    add(f"{m}.{name}{part}", row[name + part], show(row[name + part]), note + {"": "", "_low": ", lower end of the 95% interval", "_high": ", upper end"}[part])
            add(f"{m}.auc_words", row["auc"], fmt_pct(row["auc"], 0), "the same AUC in words: how often the model picks the loan that went bad out of two from one deal")
            table.append(row)
        gaps = {}
        for a, c in PAIRS:
            i, j = b.models.index(a), b.models.index(c)
            gaps[f"{a}_vs_{c}"] = pair = {}
            for name in ("auc", "log_loss", "brier"):
                digits = 3 if name == "auc" else 4
                gap = redrawn[name][i] - redrawn[name][j]
                low, high = pricing.interval(gap)
                pair |= {name: float(now[name][i, 0] - now[name][j, 0]), f"{name}_low": float(low), f"{name}_high": float(high)}
                for part in ("", "_low", "_high"):
                    add(f"{a}_vs_{c}.{name}{part}", pair[name + part], f"{pair[name + part]:+.{digits}f}", f"{MODELS[a]} less {MODELS[c].lower()}, {METRICS[name][0]}")
        rule = gaps["boosted_vs_scorecard"]
        passed.append(rule["auc_low"] > 0 and rule["log_loss_high"] < 0)
        curves = {m: S.tenths(b.hist_bad[i].sum(0), b.hist_good[i].sum(0), b.hist_sum[i].sum(0)) for i, m in enumerate(b.models) if m in ("scorecard", "boosted")}
        for m, rows in curves.items():
            for r in rows:
                add(f"{m}.tenth{r['group']}.predicted", r["predicted"], fmt_pct(r["predicted"], 1), "average predicted chance in this tenth of loans")
                add(f"{m}.tenth{r['group']}.actual", r["actual"], fmt_pct(r["actual"], 1), "share that were charged off")
        cuts = {}
        for what, values in (("year", sorted(b.deals.sale_year.unique())), ("group", ["subprime", "near-prime", "prime"])):
            cuts[what] = []
            for v in values:
                at = (b.deals["sale_year" if what == "year" else "credit_group"] == v).to_numpy()
                if not at.any():
                    continue
                part = metrics(b.take(at))
                row = {"group": str(v), "deals": int(at.sum()), "loans": int(b.loans[at].sum()), "actual": float(part["actual"][0, 0]),
                       **{f"{m}.{k}": float(part[k][i, 0]) for i, m in enumerate(b.models) for k in ("auc", "expected")}}
                cuts[what].append(row)
                add(f"{what}.{slug(str(v))}.deals", row["deals"], fmt_int(row["deals"]), "test deals")
                add(f"{what}.{slug(str(v))}.actual", row["actual"], fmt_pct(row["actual"], 2), "share charged off")
                for m in b.models:
                    if row[f"{m}.auc"] == row[f"{m}.auc"]:
                        add(f"{what}.{slug(str(v))}.{m}.auc", row[f"{m}.auc"], fmt_num(row[f"{m}.auc"], 3), METRICS["auc"][0])
                    add(f"{what}.{slug(str(v))}.{m}.expected", row[f"{m}.expected"], fmt_pct(row[f"{m}.expected"], 2), METRICS["expected"][0])
        out[str(horizon)] = {"deals": len(b.deals), "loans": int(b.loans.sum()), "charge_offs": int(b.bad.sum()), "actual": float(now["actual"][0, 0]), "models": table, "gaps": gaps,
                             "calibration": curves, "by": cuts}
    better = all(passed)
    out["boosting_better"] = better
    res.add("model.boosting_better", better, "yes" if better else "no", "risk.evidence.compare",
            "the rule fixed in advance: a better within-deal AUC and log loss at both 24 and 36 months, with both intervals clear of zero")
    return out


# --------------------------------------------------------------------------------------- in dollars
def dollars(res: Results, deals: pd.DataFrame, draws: int = config.RETURN_DRAWS) -> dict:
    """Inside each rate band of each deal: how the loans the model called safest and riskiest turned out.
    Unsubsidized loans only, as everywhere a rate is judged."""
    done = {p.stem for p in (cubes.OUT / "cash_rate_fifth").glob("*.parquet")}
    sample = pricing.eligible(deals[deals.deal.isin(done)])
    cube = pricing.load_cube("cash_rate_fifth", list(sample.deal))
    B, K = len(RATE_NAMES), cubes.FIFTHS
    band, fifth = pricing.positions(cube, "rate_band", RATE_NAMES), cube.fifth.to_numpy().astype(int)
    w = pricing.redraws(np.zeros(len(sample)), draws, config.SEED + 5)
    out = {"deals": len(sample), "bands": []}
    add = lambda k, v, t, note="": res.add(f"model.fifths.{k}", v, t, "risk.evidence.dollars", note)
    add("deals", len(sample), fmt_int(len(sample)), "test deals old enough to judge")
    names = [*RATE_NAMES, "all rates"]
    for b, name in enumerate(names):
        cash = pricing.follow(sample, cube, np.where((band == b) if b < B else (band >= 0), fifth, -1), list(range(K)))
        if cash.loans.sum() < config.MIN_BAND_LOANS:
            continue
        size = cash.out.sum(0)
        loss, left = (cash.lost - cash.came_back).sum(0) / size * PER, (cash.interest - cash.lost + cash.came_back).sum(0) / size * PER
        rate = pricing.after_losses(cash)
        draw = lambda x: (w @ x) / (w @ cash.out) * PER
        losses, lefts, rates = draw(cash.lost - cash.came_back), draw(cash.interest - cash.lost + cash.came_back), pricing.after_losses(cash, w)
        row = {"band": name, "loans": int(cash.loans.sum()), "fifths": [{"loss": float(a), "left": float(c), "return": float(r), "charged_off": float(x)}
                                                                        for a, c, r, x in zip(loss, left, rate, cash.charged_off.sum(0) / cash.loans.sum(0))]}
        for what, one, many in (("loss", loss, losses), ("left", left, lefts), ("return", rate, rates)):
            low, high = pricing.interval(many[:, -1] - many[:, 0])
            row[f"{what}_gap"], row[f"{what}_gap_low"], row[f"{what}_gap_high"] = float(one[-1] - one[0]), float(low), float(high)
        out["bands"].append(row)
        key = slug(name)
        add(f"{key}.loans", row["loans"], fmt_int(row["loans"]), "test loans in this rate band")
        for k in range(K):
            f, tag = row["fifths"][k], f"{key}.fifth{k + 1}"
            add(f"{tag}.loss", f["loss"], fmt_usd(f["loss"], 0), "net loss per $10,000 of balance at cutoff")
            add(f"{tag}.left", f["left"], fmt_usd(f["left"], 0), "interest less net loss per $10,000")
            add(f"{tag}.return", f["return"], fmt_pct(f["return"]), "yearly return after losses")
            add(f"{tag}.charged_off", f["charged_off"], fmt_pct(f["charged_off"]), "share of loans charged off")
        for part in ("", "_low", "_high"):
            add(f"{key}.loss_gap{part}", row[f"loss_gap{part}"], fmt_usd(row[f"loss_gap{part}"], 0), "riskiest fifth less safest fifth, net loss per $10,000")
            add(f"{key}.left_gap{part}", row[f"left_gap{part}"], fmt_usd(row[f"left_gap{part}"], 0), "riskiest less safest, interest less net loss per $10,000")
            add(f"{key}.return_gap{part}", row[f"return_gap{part}"], fmt_points(row[f"return_gap{part}"]), "riskiest less safest, yearly return")
    return out


# ------------------------------------------------------------------------------- what the rate knows
FOLDS = 5
PRICING = dict(objective="regression", learning_rate=0.1, num_leaves=31, min_data_in_leaf=100, feature_fraction=0.8, cat_smooth=50.0, verbose=-1,
               deterministic=True, force_col_wise=True, seed=config.SEED % 100_000)


def rate_gap(loans: F.Loans, deals: pd.DataFrame, threads: int = 0) -> np.ndarray:
    """How far each loan's rate sits above what the same lender charged on loans that look the same in the
    file, in other deals. In rate, so 0.01 is one point. Missing for subsidized loans, whose rate is not a
    price for risk, and for lenders with too few deals."""
    names = [n for n in FEATURES if n not in ("rate", "lender", "subsidized")]
    made = (deals.cutoff.map(lambda d: d.year * 12 + d.month - 1).to_numpy()[loans.deal] - loans.x[:, AT["since_made"]])[:, None]
    x = np.hstack([loans.x[:, [AT[n] for n in names]], made.astype(np.float32)])
    y, lender = loans.x[:, AT["rate"]], deals.lender.to_numpy()[loans.deal]
    priced = (loans.x[:, AT["subsidized"]] == 0) & (y > 0)
    out = np.full(len(loans), np.nan, np.float32)
    for name in pd.unique(deals.lender):
        mine = np.flatnonzero(priced & (lender == name))
        own = np.unique(loans.deal[mine])
        if len(own) < 3:
            continue
        fold = dict(zip(own, np.arange(len(own)) % FOLDS))
        part = np.array([fold[d] for d in loans.deal[mine]])
        for k in range(min(FOLDS, len(own))):
            rows = mine[part != k]
            data = lgb.Dataset(x[rows], y[rows], categorical_feature=[names.index(c) for c in ("state", "income_check", "job_check", "vehicle_type")], params={"verbose": -1})
            model = lgb.train({**PRICING, "num_threads": threads or config.threads()}, data, num_boost_round=150)
            out[mine[part == k]] = y[mine[part == k]] - model.predict(x[mine[part == k]])
    return out


def rate_knows(res: Results, pool: study.Pool, draws: int = config.RETURN_DRAWS, threads: int = 0) -> dict:
    """Loans sorted by how far the rate sits above or below what the file explains, and how often each fifth
    went bad, next to what the model without the rate expected."""
    loans, deals = pool.loans, pool.deals
    gap = rate_gap(loans, deals, threads)
    expected = np.full(len(loans), np.nan)
    for i, deal in enumerate(deals.deal):
        path = study.OUT / "risk" / f"{deal}.parquet"
        if path.exists():
            t = pq.read_table(path, columns=["loan", "fresh", "risk_boosted_no_rate"])
            at = np.flatnonzero(loans.deal == i)
            where = np.searchsorted(t["loan"].to_numpy(), loans.loan[at])
            expected[at] = np.where(t["fresh"].to_numpy()[where], t["risk_boosted_no_rate"].to_numpy()[where], np.nan)
    horizon = config.HORIZONS[-1]
    bad, known = F.label(loans.event, loans.age, horizon)
    old = deals.age.to_numpy()[loans.deal] >= horizon
    use = np.isfinite(gap) & np.isfinite(expected) & known & old
    order = np.lexsort((gap[use], loans.deal[use]))
    d, g, e, y = loans.deal[use][order], gap[use][order], expected[use][order], bad[use][order]
    starts = np.r_[0, np.flatnonzero(np.diff(d)) + 1, len(d)]
    sizes = np.diff(starts)
    fifth = ((np.arange(len(d)) - np.repeat(starts[:-1], sizes)) * FOLDS // np.repeat(sizes, sizes)).astype(int)
    slot = np.searchsorted(np.unique(d), d)
    D = len(np.unique(d))
    total = lambda x: np.bincount(slot * FOLDS + fifth, x, D * FOLDS).reshape(D, FOLDS)
    n, hit, exp, over = total(np.ones(len(d))), total(y), total(e), total(g)
    w = pricing.redraws(np.zeros(D), draws, config.SEED + 9)
    share = lambda x, by=None: (np.ones((1, D)) if by is None else by) @ x / ((np.ones((1, D)) if by is None else by) @ n)
    actual, wanted, gaps = share(hit)[0], share(exp)[0], share(over)[0]
    more, more_e = share(hit, w), share(exp, w)
    out = {"deals": D, "loans": int(len(d)), "fifths": [{"gap": float(a), "actual": float(b), "expected": float(c)} for a, b, c in zip(gaps, actual, wanted)]}
    add = lambda k, v, t, note="": res.add(f"model.rate_gap.{k}", v, t, "risk.evidence.rate_knows", note)
    add("deals", D, fmt_int(D), "test deals"), add("loans", len(d), fmt_int(len(d)), "unsubsidized test loans, up to 10,000 a deal")
    for k, f in enumerate(out["fifths"]):
        add(f"fifth{k + 1}.gap", f["gap"], fmt_points(f["gap"]), "average rate above or below what the file explains")
        add(f"fifth{k + 1}.actual", f["actual"], fmt_pct(f["actual"]), f"charged off within {horizon} months")
        add(f"fifth{k + 1}.expected", f["expected"], fmt_pct(f["expected"]), "expected by the model that is not shown the rate")
    for name, one, many in (("actual_gap", actual[-1] - actual[0], more[:, -1] - more[:, 0]),
                            ("unexplained_gap", (actual - wanted)[-1] - (actual - wanted)[0], (more - more_e)[:, -1] - (more - more_e)[:, 0]),
                            ("ratio", actual[-1] / actual[0], more[:, -1] / more[:, 0])):
        low, high = pricing.interval(many)
        for part, v in (("", one), ("_low", low), ("_high", high)):
            out[name + part] = float(v)
            add(name + part, float(v), f"{v:.2f}" if name == "ratio" else fmt_points(v), {"actual_gap": "charged off, highest fifth less lowest", "ratio": "charged off, highest fifth over lowest",
                                                                                         "unexplained_gap": "the same after taking off what the model without the rate expected"}[name])
    return out


# ------------------------------------------------------------------------------- which facts matter
def explain(res: Results, deals: pd.DataFrame, loans: int = 30_000) -> dict:
    """How much each fact moves the last model's forecast, on loans it never saw."""
    day = sorted(p.stem.split("_")[-1] for p in study.OUT.glob("boosted_off_*.txt"))[-1]
    model = lgb.Booster(model_file=str(study.OUT / f"boosted_off_{day}.txt"))
    tests = deals[deals.deal.isin({p.stem for p in (study.OUT / "risk").glob("*.parquet")}) & (deals.sold >= pd.Timestamp(day).date())]
    parts = [F.load(r.deal, i, r.first_months, r.cutoff, sample=max(500, loans // max(len(tests), 1))) for i, r in enumerate(tests.itertuples())]
    x = np.concatenate([p.x for p in parts])
    full = np.column_stack([x, np.full(len(x), 5.0, np.float32)])                 # months 13 to 15, when losses peak
    moved = np.abs(model.predict(full, pred_contrib=True))[:, :-1]
    names = model.feature_name()
    size = moved.mean(0)
    order = np.argsort(-size)
    share = size / size[[i for i, n in enumerate(names) if n != "period"]].sum()
    out = {"day": day, "loans": len(x), "deals": len(tests), "facts": [{"name": names[i], "label": LABELS[names[i]], "size": float(size[i]), "share": float(share[i])} for i in order if names[i] != "period"]}
    res.add("model.explain.loans", len(x), fmt_int(len(x)), "risk.evidence.explain", "test loans looked at")
    for rank, f in enumerate(out["facts"]):
        res.add(f"model.explain.{f['name']}.share", f["share"], fmt_pct(f["share"]), "risk.evidence.explain", "share of how far the model's forecast moves from loan to loan, by average absolute SHAP value")
        res.add(f"model.explain.{f['name']}.rank", rank + 1, str(rank + 1), "risk.evidence.explain", "rank among the facts")
    return out


def run(res: Results, deals: pd.DataFrame, pool: study.Pool | None = None, draws: int = config.RETURN_DRAWS, threads: int = 0) -> dict:
    res.drop_prefix("model.")
    out = {"compare": compare(res, deals, draws), "dollars": dollars(res, deals, draws)}
    out["rate_knows"] = rate_knows(res, pool or study.prepare(deals[deals.reconciles]), draws, threads)
    out["explain"] = explain(res, deals)
    refits = [json.loads(p.read_text()) for p in sorted(study.OUT.glob("model_*.json"))]
    out["refits"] = [{k: r[k] for k in ("day", "deals", "loans", "loan_periods", "charge_offs", "last_filing")} for r in refits]
    for r in out["refits"]:
        res.add(f"model.refit.{r['day']}.deals", r["deals"], fmt_int(r["deals"]), "risk.study.fit_all", "deals behind this refit")
        res.add(f"model.refit.{r['day']}.charge_offs", r["charge_offs"], fmt_int(r["charge_offs"]), "risk.study.fit_all", "charge-offs the models learned from")
    out["scorecard"] = {"day": refits[-1]["day"], "rows": refits[-1]["scorecard"], "states": refits[-1]["states"]}
    return out
