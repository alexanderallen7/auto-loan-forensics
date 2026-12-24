"""The study, one step at a time, from the stored deals to the numbers in results/.

Each step reads what the step before it stored and can be run again by itself. The numbers go into the
registry (results/results.json), and what the charts and tables need goes into results/data/.
"""
from __future__ import annotations

import datetime as dt
import json
import time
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
    path.write_text(json.dumps(_plain(what), separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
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
    newest = lambda d: min((p.stat().st_mtime if (p := C.OUT / t / f"{d}.parquet").exists() else 0) for t in C.TABLES)
    todo = [d for d in names if args.again or newest(d) < (R.POOL / f"{d}.parquet").stat().st_mtime]
    with ProcessPoolExecutor(args.workers) as pool:
        list(pool.map(_cube, todo))
    jobs.say(f"cubes: {len(todo)} deals added up, {len(names) - len(todo)} already done")


def pricing(args) -> None:
    from . import pricing as P
    res = Results.load()
    out = P.run(res, table())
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


def foresight(args) -> None:
    from . import foresight as F
    res = Results.load()
    out, rows, book = F.run(res, table())
    res.save(), keep("foresight", out)
    rows.to_parquet(AT_SALE)
    jobs.say(f"foresight: {len(rows)} deal forecasts, the model {'adds' if out['model_adds'] else 'does not add'} something under the plan's rule")


def ahead(args) -> None:
    from . import ahead as A
    res = Results.load()
    out, h, chosen = A.run(res, table())
    res.save(), keep("ahead", out)
    A.forecast(h, dt.date.today(), chosen, out["spread"]).to_parquet(OPEN)
    jobs.say(f"open deals: settings {out['settings']}")


def sitedata(args) -> None:
    """How much data there is, each lender and deal in numbers, the checks, and every file the site draws from."""
    from . import cases, crosscheck, foresight as F, overview, sitedata as S
    from .risk import study
    res, deals = Results.load(), table()
    checks = pq.read_table(jobs.CHECKS).to_pylist()
    facts = overview.run(res, deals)
    keep("left_out", overview.left_out(res, deals, checks))
    crosscheck.run(res, deals, checks)
    book = F.load(deals)
    cases.run(res, deals, book)
    res.save()
    S.run(res, deals, facts, pd.read_parquet(OPEN), pd.read_parquet(AT_SALE), jobs.say)
    jobs.say(f"site data: {len(res.entries):,} numbers registered in all")


def site(args) -> None:
    from . import sitebuild
    sitebuild.build(log=jobs.say)


def results(args) -> None:
    from .results import load_all
    path = load_all().write_markdown()
    jobs.say(f"results: wrote {path.name}")


STEPS = {"deals": deals, "cubes": cubes, "pricing": pricing, "models": models, "evidence": evidence, "foresight": foresight, "ahead": ahead, "sitedata": sitedata,
         "results": results, "site": site}


def everything(args) -> None:
    """From the stored deals to the results."""
    for name, step in STEPS.items():
        began = time.time()
        step(args)
        jobs.say(f"{name}: done in {time.time() - began:.0f}s")
