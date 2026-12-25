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


def comments(args) -> None:
    """What lenders say their own columns mean (Exhibit 103). No result uses it."""
    import pandas as pd

    from . import build, jobs
    from .ingest import comments as C
    from .sec.client import Client
    deals = build.table()
    C.run(Client(), pd.read_parquet(jobs.FILINGS_INDEX), dict(zip(deals.deal, pd.to_datetime(deals.sold).dt.date)), jobs.say)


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


def study(args) -> None:
    from . import build
    build.STEPS[args.step](args)


def databricks(args) -> None:
    """The same dbt project on Databricks. Not part of "all", because it needs a workspace and a sign-in."""
    from . import databricks as D
    D.run(args.profile)


def update(args) -> None:
    """What open deals have filed since: their numbers, new forecasts, the score of the old ones, and the site. Not part
    of "all", because it needs none of the loan history."""
    from . import repo, sitebuild
    from . import update as U
    try:
        U.command(push=args.push, again=args.again)
    except (U.NoAnswer, repo.NotNow) as err:
        raise SystemExit(f"update: {err}") from err
    except sitebuild.SiteError as err:
        raise SystemExit(f"{err}\nNothing was committed. To put the files back: git restore {' '.join(repo.OURS)}") from err


def everything(args) -> None:
    """Every step in order. Downloads already done are skipped."""
    from . import build
    for name in ("index", "outside", "prospectuses", "reports", "forecasts", "loans", "rules", "check", "deals", "comments"):      # the notes need the day of each sale
        args.step = name
        try:
            STEPS[name](args)
        except SystemExit as stop:                              # some filings could not be read; the check names the deals
            if stop.code not in (0, 1, None):
                raise
    build.everything(args)


STEPS = {"all": everything, "index": index, "outside": outside, "prospectuses": documents, "reports": documents, "forecasts": forecasts,
         "loans": loans, "comments": comments, "rules": tidy, "check": check, "databricks": databricks, "update": update,
         **dict.fromkeys(("deals", "bonds", "cubes", "pricing", "models", "evidence", "trace", "foresight", "stress", "ahead", "rcheck", "sitedata", "excel", "warehouse", "marts", "results", "figures", "papers", "site"), study)}


SAYS = {
    "all": "every step below but databricks and update, in order",
    "index": "find the deals in the SEC's quarterly lists of filings",
    "outside": "Treasury yields, and the delinquency rates from LoanTape used as a check",
    "prospectuses": "read each deal's prospectus (Form 424B)",
    "reports": "read each deal's monthly reports (Form 10-D)",
    "forecasts": "the losses each lender published before the sale",
    "loans": "read every loan file (126 GB to download, and none of it is kept)",
    "comments": "what lenders say their own columns mean (Exhibit 103)",
    "rules": "give every lender's columns one meaning",
    "check": "add up each deal's loans and compare them with its reports",
    "databricks": "build the same tables on Databricks and compare them. Needs a sign-in there",
    "update": "the weekly refresh: what open deals have filed since",
    "deals": "one row for each deal",
    "bonds": "each deal's classes of bonds and what they are still owed",
    "cubes": "each deal's cash by month, for groups of loans",
    "pricing": "returns after losses, by rate, score, lender and year",
    "models": "fit the models at ten dates and score them (about an hour)",
    "evidence": "how well the models told good loans from bad ones",
    "trace": "check that nothing from after a sale got into the models",
    "foresight": "the published losses and the model's, against what happened",
    "stress": "how far the answers move without one lender or one part of the method",
    "ahead": "forecasts for the deals still running",
    "rcheck": "work the main numbers out again in R (about 45 minutes)",
    "sitedata": "the files the website draws from",
    "excel": "the Excel model",
    "warehouse": "the raw tables dbt starts from",
    "marts": "the final tables, built by dbt on DuckDB",
    "results": "write RESULTS.md, with every published number",
    "figures": "the charts in docs/figures and the replay",
    "papers": "README.md, the validation report and the Databricks page",
    "site": "build the website into _site",
}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="alf", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="steps:\n" + "\n".join(f"  {name:13} {SAYS[name]}" for name in STEPS))
    p.add_argument("step", choices=list(STEPS), metavar="step", help="one of the steps below")
    p.add_argument("--deals", type=lambda s: s.split(","), help="only these deals, separated by commas")
    p.add_argument("--workers", type=int, default=3, help="how many deals to work on at once (default 3)")
    p.add_argument("--again", action="store_true", help="load a deal again even if it is already stored. With update: read the filings that were left out once more")
    p.add_argument("--push", action="store_true", help="with update: commit what it wrote and push it, once the site has passed its checks")
    p.add_argument("--profile", help="which sign-in of the databricks command line tool to use")
    args = p.parse_args(argv)
    STEPS[args.step](args)
