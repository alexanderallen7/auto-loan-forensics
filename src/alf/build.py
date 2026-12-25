"""The study, one step at a time, from the stored deals to the numbers in results/.

Each step reads what the step before it stored and can be run again by itself. The numbers go into the
registry (results/results.json), and what the charts and tables need goes into results/data/.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config, jobs
from .results import Results

DATA = config.ROOT / "results" / "data"
AT_SALE, OPEN = config.LAKE / "foresight.parquet", config.LAKE / "open.parquet"      # one row per deal: forecasts at the sale, and today's


def _plain(x):
    if isinstance(x, (np.integer, np.bool_)):
        return x.item()
    if isinstance(x, np.floating):
        return None if np.isnan(x) else round(float(x), 7)
    if isinstance(x, np.ndarray):
        return [_plain(v) for v in x.tolist()]
    if isinstance(x, (dt.date, pd.Timestamp)):
        return str(x)[:10]
    if isinstance(x, float):
        return None if x != x else round(x, 7)
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x


def keep(name: str, what) -> Path:
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / f"{name}.json"
    config.save_text(path, json.dumps(_plain(what), separators=(",", ":"), ensure_ascii=False) + "\n")
    return path


def read(name: str):
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def table() -> pd.DataFrame:
    """The deals table, one row per deal."""
    from . import deals
    return pq.read_table(deals.OUT).to_pandas()


def deals(args) -> None:
    from . import deals as D
    t = D.build()
    good = sum(t["reconciles"].to_pylist())
    jobs.say(f"deals: {t.num_rows} deals, {good} reconcile, {sum(t['loans'].to_pylist()):,} loans")


def _cube(deal: str) -> None:
    from . import cubes
    cubes.build(deal, threads=2)


def cubes(args) -> None:
    from . import cubes as C
    from .ingest import rules as R
    names = [d for d in table().deal if not args.deals or d in args.deals]
    newest = lambda d: min((p.stat().st_mtime if (p := C.OUT / t / f"{d}.parquet").exists() else 0) for t in C.EVERY_TABLE)
    todo = [d for d in names if args.again or newest(d) < (R.POOL / f"{d}.parquet").stat().st_mtime]
    with ProcessPoolExecutor(args.workers) as pool:
        list(pool.map(_cube, todo))
    jobs.say(f"cubes: {len(todo)} deals added up, {len(names) - len(todo)} already done")


def pricing(args) -> None:
    from . import pricing as P
    from .ingest import bonds as B
    res = Results.load()
    out = P.run(res, table(), bonds=pq.read_table(B.OUT).to_pandas())
    res.save(), keep("pricing", out)
    jobs.say(f"pricing: {out['all']['deals'] if 'deals' in out['all'] else ''} deals judged, {len(res.entries):,} numbers registered in all")


def models(args) -> None:
    from .risk import study
    study.run(table(), jobs.say, config.threads())


def _by_risk(path: str) -> None:
    from . import cubes as C
    C.by_risk(Path(path).stem, path)


def evidence(args) -> None:
    from . import cubes as C
    from .risk import evidence as E
    from .risk import study
    risk = sorted((study.OUT / "risk").glob("*.parquet"))
    old = C.OUT / "cash_rate_fifth"
    for p in old.glob("*.parquet"):                              # a deal the models no longer score
        if p.stem not in {r.stem for r in risk}:
            p.unlink()
    with ProcessPoolExecutor(args.workers) as pool:
        list(pool.map(_by_risk, map(str, risk)))
    res = Results.load()
    out = E.run(res, table(), threads=config.threads())
    res.save(), keep("model", out)
    jobs.say(f"evidence: {len(risk)} deals scored, {len(res.entries):,} numbers registered in all")


def trace(args) -> None:
    """Where the ranking comes from, and whether anything from after the sale got in."""
    from .risk import trace as T
    res = Results.load()
    out = T.run(res, table(), jobs.say)
    res.save(), keep("trace", out)
    jobs.say(f"trace: {out['deals']} deals, inputs filed by the sale for {out['filed_by_the_sale']}")


def foresight(args) -> None:
    from . import foresight as F
    res = Results.load()
    out, rows, book = F.run(res, table())
    res.save(), keep("foresight", out)
    rows.to_parquet(AT_SALE)
    jobs.say(f"foresight: {len(rows)} deal forecasts, the model {'adds' if out['model_adds'] else 'does not add'} something under the plan's rule")


def stress(args) -> None:
    """How far the answers move without one lender, or with a part of the loss forecast off."""
    from .risk import stress as X
    res = Results.load()
    out = X.run(res, table(), pd.read_parquet(AT_SALE), jobs.say)
    res.save(), keep("stress", out)
    held = sum(v["same_side"] for v in out["without_one"].values())
    jobs.say(f"stress: {held} of {len(out['without_one'])} comparisons keep their sign whichever lender is left out")


def rcheck(args) -> None:
    """How every loan ended, one lender's curves and the scorecard, worked out again in R."""
    from . import rcheck as C
    if C.rscript():
        C.compute(table(), jobs.say)
    else:
        jobs.say("rcheck: R is not installed, so the stored comparison is used")
    res = Results.load()
    C.register(res)
    res.save()
    jobs.say(f"rcheck: {res.text('validation.endings.apart')} of {res.text('validation.endings.loans')} loans end differently, largest gap in a weight {res.text('validation.weights.worst_gap_off')}")


def ahead(args) -> None:
    """How the forecasts of open deals would have done, today's forecasts, and the small files the weekly job goes on from."""
    from . import ahead as A, live, overview, sitedata as S, update as U
    from .ingest import index as ix
    from .ingest.deal_months import lender_of
    res, deals, day, checked = Results.load(), table(), dt.date.today(), jobs.checked()
    deals = deals[deals.reconciles]
    out, h, chosen = A.run(res, deals)
    S.save_csv("deal_months.csv", S.month_rows(table().sort_values(["sold", "deal"]).deal))
    index = pd.read_parquet(jobs.FILINGS_INDEX)
    files = pd.DataFrame([r for deal in deals[~deals.ended].deal for r in live.last_year(deal, day)])
    store = live.export(h, deals, out, day, files, index[index.deal.isin(deals.deal) & index.form.isin(U.FORMS)], checked)
    light = live.history(store)
    worst = live.against(res, A.forecast(h, day, chosen, out["spread"]), live.forecast(store, light, day))
    res.save(), keep("ahead", out)
    live.current(store).to_parquet(OPEN)
    unread = sorted(set(index.deal) - set(table().deal))
    U.publish(store, light, S.OUT, config.LIVE_JSON, {}, checked, [overview.deal_name(d, lender_of(d), ix.BY_SLUG[lender_of(d)].name) for d in unread], fresh=True)
    jobs.say(f"open deals: settings {out['settings']}, {len(store.state):,} balances kept for {len({r['deal'] for r in store.state})} deals, forecasts within {worst * 100:.3f} points of the full method's")


def sitedata(args) -> None:
    """How much data there is, each lender and deal in numbers, the checks, and every file the site draws from."""
    from . import cases, crosscheck, foresight as F, overview, sitedata as S
    from .ingest import bonds as B
    from .risk import study
    res, deals = Results.load(), table()
    checks = pq.read_table(jobs.CHECKS).to_pylist()
    facts = overview.run(res, deals, paid_in=pd.read_parquet(B.PAID_IN))
    keep("left_out", overview.left_out(res, deals, checks))
    crosscheck.run(res, deals, checks)
    book = F.load(deals)
    cases.run(res, deals, book, facts["deals"])
    res.save()
    S.run(res, deals, facts, pd.read_parquet(OPEN), pd.read_parquet(AT_SALE), jobs.say)
    jobs.say(f"site data: {len(res.entries):,} numbers registered in all")


def site(args) -> None:
    from . import sitebuild
    sitebuild.build(log=jobs.say)


def bonds(args) -> None:
    """Every deal's bond classes, from its first monthly report, and what its later ones say they are owed."""
    from .ingest import bonds as B
    got, missing = B.build(table())
    paid_in, owed = pd.read_parquet(B.PAID_IN), pd.read_parquet(B.OWED)
    given = paid_in[paid_in.source == "lender"]
    jobs.say(f"bonds: {got.deal.nunique()} deals' classes read. Not read: {missing or 'none'}. Balances for {len(owed):,} months. Lenders paid ${given.amount.sum():,.0f} into {given.deal.nunique()} deals")


def warehouse(args) -> None:
    """The raw tables the dbt project starts from."""
    from . import warehouse as W
    W.run(table())


def marts(args) -> None:
    """The final tables: dbt on DuckDB, then a copy of them for the Power BI report."""
    from . import powerbi
    powerbi.run_dbt()
    powerbi.run()


def excel(args) -> None:
    """The Excel model. On Windows with Excel, Excel then adds the PivotTable and every deal is compared with Python."""
    from . import excel as X
    from .ingest import bonds as B
    from .ingest import forecasts as F
    res, deals = Results.load(), table()
    told = {r["deal"]: r for r in pq.read_table(F.OUT).to_pylist()}
    book = X.run(res, deals, pd.read_parquet(OPEN), pd.read_parquet(B.OUT), told, pd.read_parquet(B.PAID_IN), pd.read_parquet(B.OWED))
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        jobs.say("excel: written, without the PivotTable and the values, which need desktop Excel")
        return
    from . import exceltools as E
    done = E.finish(X.PATH)
    proof = E.prove(X.PATH, book, log=jobs.say)
    if done["errors"] or done["stray"] or not str(done["checks"]).startswith("Pass") or proof["failed"]:
        apart = Counter(x.split(": ", 1)[-1] for x in proof["failed"])            # a total that fails shows up again under every deal
        raise SystemExit("\n".join(["excel: something does not match", str(done["checks"]), *done["errors"][:20], *done["stray"][:20], *(f"{n} times: {x}" for x, n in apart.most_common(40))]))
    X.proved(res, proof)
    res.save()
    jobs.say(f"excel: {len(book.deals)} deals. {done['checks']}. {proof['numbers']:,} numbers match the Python version, the worst by ${proof['worst']['dollars']:.6f}")


def results(args) -> None:
    from .results import load_all
    path = load_all().write_markdown()
    jobs.say(f"results: wrote {path.name}")


def figures(args) -> None:
    """The charts in docs/figures, the replay and the preview image."""
    from . import figures as G
    from .results import load_all
    G.build(load_all(), jobs.say)


def papers(args) -> None:
    """README.md and docs/model_validation.md, from their templates."""
    from . import papers as P
    from .results import load_all
    P.build(load_all(), jobs.say)


STEPS = {"deals": deals, "bonds": bonds, "cubes": cubes, "pricing": pricing, "models": models, "evidence": evidence, "trace": trace, "foresight": foresight, "stress": stress, "ahead": ahead, "rcheck": rcheck, "sitedata": sitedata,
         "excel": excel, "warehouse": warehouse, "marts": marts, "results": results, "figures": figures, "papers": papers, "site": site}


def everything(args) -> None:
    """From the stored deals to the results."""
    for name, step in STEPS.items():
        began = time.time()
        step(args)
        jobs.say(f"{name}: done in {time.time() - began:.0f}s")
