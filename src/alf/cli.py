"""One command for each step: python -m alf <step>."""
from __future__ import annotations

import argparse


def index(args) -> None:
    import pyarrow.parquet as pq

    from . import jobs
    from .ingest import index as ix
    from .sec.client import Client
    rows, deals, out, look = ix.sort_out(ix.load(Client()))
    pq.write_table(rows, jobs.FILINGS_INDEX)
    loans = sum(f in ix.LOAN_FORMS for f in rows["form"].to_pylist())
    jobs.say(f"index: {len(deals)} deals, {loans:,} loan filings. Left out: {dict(out)}. To look at: {look}")


def outside(args) -> None:
    from . import jobs
    from .ingest import outside as src
    jobs.say(f"outside: {src.load_yields():,} days of Treasury yields, {src.load_benchmark():,} rows from LoanTape")


def documents(args) -> None:
    from . import jobs
    raise SystemExit(1 if jobs.documents(args.step, args.workers, args.deals) else 0)


def loans(args) -> None:
    from . import jobs
    raise SystemExit(1 if jobs.loans(args.workers, args.deals, args.again) else 0)


def tidy(args) -> None:
    from . import jobs
    raise SystemExit(1 if jobs.tidy(args.workers, args.deals, args.again) else 0)


def forecasts(args) -> None:
    from . import jobs
    raise SystemExit(1 if jobs.forecasts(args.workers) else 0)


def check(args) -> None:
    from . import jobs
    jobs.check(args.workers, args.deals)


STEPS = {"rules": tidy, "forecasts": forecasts, "check": check, "loans": loans, "index": index, "outside": outside, "reports": documents, "prospectuses": documents}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="alf", description=__doc__)
    p.add_argument("step", choices=list(STEPS))
    p.add_argument("--deals", type=lambda s: s.split(","), help="only these deals, separated by commas")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--again", action="store_true", help="load a deal again even if it is already stored")
    args = p.parse_args(argv)
    STEPS[args.step](args)
