"""Long downloads, one deal at a time across a few processes. Stopping and starting again is safe:
a deal's files are written whole or not at all, and finished work is skipped."""
from __future__ import annotations

import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import config
from .ingest import index as ix

PILOT = ("exeter-2022-1", "santander-drive-2022-1", "bridgecrest-2024-1", "carmax-2022-1", "gm-financial-2022-1",
         "hyundai-2022-a")
FIRST = ("santander-drive", "drive", "exeter", "exeter-select", "bridgecrest", "americredit", "carvana",
         "carmax-select", "world-omni-select")                # subprime and near-prime lenders load first
FILINGS_INDEX = config.LAKE / "filings_index.parquet"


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
    return (deal, *documents.load_deal(deal, rows, folder))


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


def _loans(deal: str, rows: list[dict], threads: int) -> tuple[str, dict]:
    from .ingest import loans as L
    began = time.time()
    try:
        notes = L.load_deal(deal, rows, threads=threads)
    except Exception as err:                                   # the deal is reported and the run goes on
        return deal, {"error": f"{type(err).__name__}: {str(err)[:200]}"}
    notes["seconds"] = round(time.time() - began, 1)
    return deal, notes


def loans(workers: int = 3, only: list[str] | None = None, again: bool = False, threads: int = 3) -> int:
    from .ingest import loans as L
    deals = {d: r for d, r in by_deal(ALL_FORMS).items() if not only or d in only}
    todo = {d: r for d, r in deals.items() if again or not (L.FILES / f"{d}.parquet").exists()}
    size = lambda rows: sum(r["form"] in ix.LOAN_FORMS for r in rows)
    total = sum(map(size, todo.values()))
    say(f"loans: {len(todo)} deals to load, {total:,} loan files. {len(deals) - len(todo)} are already stored")
    began, files, down, bad = time.time(), 0, 0, 0
    with ProcessPoolExecutor(workers, max_tasks_per_child=12) as pool:
        for job in as_completed([pool.submit(_loans, d, r, threads) for d, r in todo.items()]):
            deal, n = job.result()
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
