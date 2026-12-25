"""Long downloads, one deal at a time across a few processes. Stopping and starting again is safe:
a deal's files are written whole or not at all, and finished work is skipped."""
from __future__ import annotations

import datetime as dt
import queue
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import config
from .ingest import index as ix

PILOT = ("exeter-2022-1", "santander-drive-2022-1", "bridgecrest-2024-1", "carmax-2022-1", "gm-financial-2022-1",
         "hyundai-2022-a")
FIRST = ("santander-drive", "drive", "exeter", "exeter-select", "bridgecrest", "americredit", "carvana",
         "carmax-select", "world-omni-select")                # subprime and near-prime lenders load first
FILINGS_INDEX = config.LAKE / "filings_index.parquet"
CHECKS = config.LAKE / "checks.parquet"


def checked(file: Path = FILINGS_INDEX) -> dt.date:
    """The day the SEC's list of filings was last read, which is the day `alf index` saved it."""
    return dt.date.fromtimestamp(file.stat().st_mtime)


def lender_of(deal: str) -> str:
    return deal.rsplit("-20", 1)[0]


def by_deal(forms: tuple[str, ...]) -> dict[str, list[dict]]:
    """Each deal's filings of some forms, oldest first, with the deals in loading order."""
    table = pq.read_table(FILINGS_INDEX)
    keep = pc.is_in(table["form"], value_set=__import__("pyarrow").array(forms))
    out: dict[str, list[dict]] = {}
    for r in table.filter(keep).sort_by([("filed", "ascending"), ("accession", "ascending")]).to_pylist():
        out.setdefault(r["deal"], []).append(r)
    rank = {lender: i for i, lender in enumerate(FIRST)}
    slugs = [x.slug for x in ix.LENDERS]
    year = lambda d: d.rsplit("-20", 1)[1]
    key = lambda d: (d not in PILOT, rank.get(lender_of(d), len(rank)) >= len(rank), year(d), slugs.index(lender_of(d)), d)
    return {d: out[d] for d in sorted(out, key=key)}


def say(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)


def _documents(deal: str, rows: list[dict], what: str) -> tuple[str, int, list[str]]:
    from .ingest import documents
    folder = documents.REPORTS if what == "reports" else documents.PROSPECTUSES
    try:
        return (deal, *documents.load_deal(deal, rows, folder))
    except Exception as err:                                   # the deal is reported and the run goes on
        return deal, 0, [f"everything: {type(err).__name__} {str(err)[:200]}"]


def documents(what: str, workers: int = 3, only: list[str] | None = None) -> int:
    forms = ("10-D", "10-D/A") if what == "reports" else ("424B1", "424B2", "424B3", "424B4", "424B5")
    deals = {d: r for d, r in by_deal(forms).items() if not only or d in only}
    say(f"{what}: {len(deals)} deals, {sum(map(len, deals.values())):,} filings")
    done = added = bad = 0
    with ProcessPoolExecutor(workers) as pool:
        for job in as_completed([pool.submit(_documents, d, r, what) for d, r in deals.items()]):
            deal, n, failed = job.result()
            done, added, bad = done + 1, added + n, bad + len(failed)
            for f in failed:
                say(f"  {deal} missed {f}")
            if n and (done % 10 == 0 or done == len(deals)):
                say(f"{what}: {done} of {len(deals)} deals, {added:,} added, {bad} missed")
    say(f"{what}: finished, {added:,} added, {bad} missed")
    return bad


ALL_FORMS = ("ABS-EE", "ABS-EE/A", "10-D", "10-D/A", "424B1", "424B2", "424B3", "424B4", "424B5")


def renewed(call, tasks: list[tuple], workers: int, every: int = 12):
    """Run `call` on each task and yield results as they come. Each worker is one process, replaced after
    `every` tasks so memory does not build up. The standard pool can do that too, but it stops for good when
    all of its processes reach their limit at once, which is how the first full download got stuck."""
    waiting, results = queue.Queue(), queue.Queue()
    for task in tasks:
        waiting.put(task)

    def work() -> None:
        pool, used = None, 0
        while True:
            try:
                task = waiting.get_nowait()
            except queue.Empty:
                break
            if pool is None or used >= every:
                if pool:
                    pool.shutdown()
                pool, used = ProcessPoolExecutor(1), 0
            try:
                results.put((task, pool.submit(call, *task).result(), None))
                used += 1
            except Exception as err:                             # the process died: say so, and start another
                results.put((task, None, err))
                used = every
        if pool:
            pool.shutdown()

    for _ in range(workers):
        threading.Thread(target=work, daemon=True).start()
    for _ in tasks:
        yield results.get()


def _loans(deal: str, rows: list[dict], threads: int, cutoff, stated) -> tuple[str, dict]:
    from .ingest import loans as L
    began = time.time()
    try:
        notes = L.load_deal(deal, rows, threads=threads, cutoff=cutoff, stated=stated)
    except Exception as err:                                   # the deal is reported and the run goes on
        return deal, {"error": f"{type(err).__name__}: {str(err)[:200]}"}
    notes["seconds"] = round(time.time() - began, 1)
    return deal, notes


def loans(workers: int = 3, only: list[str] | None = None, again: bool = False, threads: int = 3) -> int:
    from .ingest import loans as L
    deals = {d: r for d, r in by_deal(ALL_FORMS).items() if not only or d in only}
    todo = {d: r for d, r in deals.items() if again or L.stored_version(d) < L.VERSION}
    size = lambda rows: sum(r["form"] in ix.LOAN_FORMS for r in rows)
    total = sum(map(size, todo.values()))
    say(f"loans: {len(todo)} deals to load, {total:,} loan files. {len(deals) - len(todo)} are already stored")
    from .ingest import forecasts as F
    told = {r["deal"]: (r["cutoff"], r["balance_stated"]) for r in pq.read_table(F.OUT, columns=["deal", "cutoff", "balance_stated"]).to_pylist()} if F.OUT.exists() else {}
    began, files, down, bad = time.time(), 0, 0, 0
    for task, got, err in renewed(_loans, [(d, r, threads, *told.get(d, (None, None))) for d, r in todo.items()], workers):
        deal, n = got or (task[0], {"error": f"{type(err).__name__}: {str(err)[:200]}"})
        if "error" in n:
            bad += 1
            say(f"  {deal} FAILED {n['error']}")
            continue
        files, down = files + n["files"], down + n["fetched"]
        pace = (time.time() - began) / max(files, 1)
        odd = {k: n[k] for k in ("added_later", "repeated_loans", "missing_months", "never_reported") if n[k]}
        if n.get("balance_jumps", 0) > 0.001:
            odd["balance_jumps"] = round(n["balance_jumps"], 4)
        say(f"  {deal}: {n['loans']:,} loans, {n['months']} months, {n['rows']:,} rows, {n['fetched'] / 1e6:,.0f} MB in {n['seconds']}s. "
            f"{files:,} of {total:,} files, {down / 1e9:.1f} GB, about {pace * (total - files) / 3600:.1f} hours left. {odd or ''}")
    say(f"loans: finished in {(time.time() - began) / 3600:.2f} hours, {bad} failed")
    return bad


def _rules(deal: str) -> dict:
    from .ingest import rules
    try:
        return rules.tidy_deal(deal)
    except Exception as err:                                   # the deal is reported and the run goes on
        return {"deal": deal, "error": f"{type(err).__name__}: {str(err)[:200]}"}


def tidy(workers: int = 4, only: list[str] | None = None, again: bool = False) -> int:
    """Make the stored loan files alike and work out how each loan ended. No downloads."""
    from .ingest import loans as L, rules
    stored = sorted((p.stem for p in L.FILES.glob("*.parquet") if L.stored_version(p.stem) == L.VERSION and (not only or p.stem in only)),
                    key=lambda d: -(L.RAW_MONTHS / f"{d}.parquet").stat().st_size)
    todo = [d for d in stored if again or not rules.up_to_date(d)]
    began, bad = time.time(), 0
    with ProcessPoolExecutor(workers) as pool:
        for n in pool.map(_rules, todo):
            if "error" in n:
                bad += 1
                say(f"  {n['deal']} FAILED {n['error']}")
    say(f"rules: {len(todo)} deals worked out in {time.time() - began:.0f} seconds, {bad} failed, {len(stored) - len(todo)} already done")
    return bad


def _forecast(deal: str) -> dict:
    from .ingest import forecasts
    try:
        return forecasts.read_one(deal)
    except Exception as err:                                   # the deal is reported and the run goes on
        return {"deal": deal, "error": f"{type(err).__name__}: {str(err)[:200]}"}


def forecasts(workers: int = 4) -> int:
    """Read every stored prospectus: the lender's loss assumption, the cutoff date and the size of the pool."""
    from .ingest import documents, forecasts as F
    deals = sorted(p.stem for p in documents.PROSPECTUSES.glob("*.parquet"))
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(_forecast, deals, chunksize=6))
    bad = [r for r in rows if "error" in r]
    for r in bad:
        say(f"  {r['deal']} FAILED {r['error']}")
    good = F.save([r for r in rows if "error" not in r])
    say(f"forecasts: {good.num_rows} prospectuses, {sum(good['published'].to_pylist())} with a loss assumption, {len(bad)} failed")
    return len(bad)


def _check(deal: str, stated: tuple) -> dict:
    from .ingest import deal_months
    try:
        _, unread = deal_months.build(deal)
        return {**deal_months.reconcile(deal, *stated), "unread": unread}
    except Exception as err:                                   # the deal is reported and the run goes on
        return {"deal": deal, "passes": False, "error": f"{type(err).__name__}: {str(err)[:200]}", "unread": []}


def check(workers: int = 4, only: list[str] | None = None) -> int:
    """Read every deal's monthly reports again and compare its loan files with them."""
    import pyarrow as pa

    from .ingest import documents, forecasts as F, rules
    stated = {r["deal"]: (r["loans_stated"], r["balance_stated"]) for r in pq.read_table(F.OUT, columns=["deal", "loans_stated", "balance_stated"]).to_pylist()}
    deals = sorted(p.stem for p in rules.POOL.glob("*.parquet") if (documents.REPORTS / p.name).exists() and (not only or p.stem in only))
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(_check, deals, [stated.get(d, ()) for d in deals], chunksize=4))
    failed = [r for r in rows if not r["passes"]]
    for r in failed:
        why = r.get("error") or "; ".join(f"{k.replace('_', ' ')} {r[k + '_ours']:,.0f} against {r[k + '_theirs']:,.0f}, limit {r[k + '_limit']:,.0f}"
                                          for k in ("loans", "charge_offs", "net_loss") if r.get(k + "_pass") is False) or "nothing to compare"
        say(f"  {r['deal']} does not reconcile: {why}")
    if not only:
        names = sorted({k for r in rows for k in r})
        pq.write_table(pa.Table.from_pylist([{k: r.get(k) for k in names} for r in rows]), CHECKS)
    say(f"check: {len(rows) - len(failed)} of {len(rows)} deals reconcile")
    return len(failed)
