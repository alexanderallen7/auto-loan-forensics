"""The project on Databricks, in one command: python -m alf databricks --profile <name>

Uploads the tables to a volume, deploys the bundle in databricks.yml, runs its job (load, dbt, compare, returns)
and reads the answers back. They are registered only when every final table is the same as DuckDB's and every
return solved in SQL is the study's. The command line tool does the signing in, so nothing here sees a password.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import duckdb

from . import config, jobs, powerbi, warehouse
from .results import Results, fmt_int, slug

FILES = ("deals", "forecasts", "forecast_curves", "deal_months", "file_months", "group_months")      # the loans are a folder of files
FAMILIES = {"Interest rate": "rate", "Credit score": "score", "Year sold": "year"}


def tool() -> str:
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    found = shutil.which("databricks") or next(map(str, winget.glob("Databricks.DatabricksCLI*/databricks.exe")), None)
    if not found:
        raise SystemExit("The databricks command line tool is not installed. On Windows: winget install Databricks.DatabricksCLI")
    return found


class Workspace:
    """Everything goes through the command line tool and the profile it is signed in with."""

    def __init__(self, profile: str | None):
        self.tail = ["--profile", profile] if profile else []

    def ask(self, *words: str) -> str:
        done = subprocess.run([tool(), *words, *self.tail], cwd=config.ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode:
            raise SystemExit(f"databricks {' '.join(words[:3])}: {(done.stderr or done.stdout)[-3000:]}")
        return done.stdout

    def bundle(self) -> dict:
        return json.loads(self.ask("bundle", "summary", "--output", "json"))

    def upload(self, source: Path, target: str) -> None:
        if source.is_dir():                                   # files from an earlier upload that are not part of this one
            kept = {p.name for p in source.iterdir()}
            for name in self.ask("fs", "ls", target).split() if self._there(target) else []:
                if name not in kept:
                    self.ask("fs", "rm", f"{target}/{name}")
        self.ask("fs", "cp", str(source), target, "--overwrite", *(["--recursive"] if source.is_dir() else []))

    def _there(self, folder: str) -> bool:
        parent, name = folder.rsplit("/", 1)
        return name in self.ask("fs", "ls", parent).split()

    def query(self, sql: str, on: str) -> list[dict]:
        said = json.loads(self.ask("api", "post", "/api/2.0/sql/statements", "--json", json.dumps({"statement": sql, "warehouse_id": on, "wait_timeout": "50s"})))
        while said["status"]["state"] in ("PENDING", "RUNNING"):
            time.sleep(3)
            said = json.loads(self.ask("api", "get", f"/api/2.0/sql/statements/{said['statement_id']}"))
        if said["status"]["state"] != "SUCCEEDED":
            raise SystemExit(f"databricks query: {said['status']}")
        names = [c["name"] for c in said["manifest"]["schema"]["columns"]]
        return [dict(zip(names, row)) for row in said["result"].get("data_array", [])]


def uploads(folder: Path = warehouse.OUT) -> list[tuple[Path, str]]:
    """What goes up, and its place in the volume."""
    return [(folder / f"{name}.parquet", f"{name}.parquet") for name in FILES] + [(folder / "loans", "loans"), (folder / "marts", "duckdb")]


def final_tables() -> list[str]:
    return sorted(p.stem for p in (powerbi.DBT_FOLDER / "models" / "marts").glob("*.sql"))


def copy_finals(folder: Path = warehouse.OUT) -> None:
    """DuckDB's final tables as files, for the warehouse to compare its own with."""
    out = folder / "marts"
    out.mkdir(exist_ok=True)
    con = duckdb.connect(str(powerbi.DATABASE), read_only=True)
    for name in final_tables():
        con.sql(f"copy {name} to '{(out / f'{name}.parquet').as_posix()}' (format parquet, compression zstd)")
    con.close()


def prove(res: Results, tables: list[dict], returns: list[dict], loans: int) -> None:
    """Register what the warehouse answered, or stop at the first thing that is not what DuckDB and the study say."""
    compared = {t["table_name"]: t for t in tables}
    wrong = [f"{name} was not compared" for name in final_tables() if name not in compared]
    apart = {name: int(t["only_in_databricks"]) + int(t["only_in_duckdb"]) for name, t in compared.items()}
    wrong += [f"{name}: {n:,} rows are in one database only" for name, n in apart.items() if n]
    for r in returns:
        key = "pricing.all" if r["grouped_by"] == "All loans" else f"pricing.{FAMILIES[r['grouped_by']]}.{slug(r['name'].lower())}"
        for mine, theirs in (("kept", "return"), ("charged", "charged")):
            have = res.entries.get(f"{key}.{theirs}")
            if have is None or not powerbi.agree(float(r[mine]), float(have["value"])):
                wrong.append(f"{r['grouped_by']}, {r['name']}: {mine} is {r[mine]} here and {have and have['value']} in the study")
    if loans != res.value("data.loans"):
        wrong.append(f"{loans:,} loans were loaded and the study has {res.value('data.loans'):,}")
    if wrong:
        raise SystemExit("\n".join(["databricks: something does not match", *wrong[:40]]))
    res.drop_prefix("databricks.")
    rows = sum(int(t["rows_databricks"]) for t in tables)
    for key, value, note in (("tables", len(compared), "final tables built on Databricks that are the same as DuckDB's, row by row"), ("rows", rows, "rows in those tables"),
                             ("rows_apart", sum(apart.values()), "rows that only one of the two databases has"), ("loans", loans, "loans loaded on Databricks"),
                             ("returns", len(returns), "yearly returns solved in SQL on Databricks that match the study's")):
        res.add(f"databricks.{key}", value, fmt_int(value), "databricks.prove", note)


def project() -> dict[str, int]:
    """How many models and data tests the dbt project has, from dbt's own list of them."""
    listed = powerbi.DBT_FOLDER / "target" / "manifest.json"
    if not listed.exists():
        raise SystemExit("run python -m alf marts first, which builds the same tables with DuckDB")
    kinds = [n["resource_type"] for n in json.loads(listed.read_text(encoding="utf-8"))["nodes"].values()]
    return {"models": kinds.count("model"), "tests": kinds.count("test")}


def run(profile: str | None = None) -> None:
    there, sizes = Workspace(profile), project()
    copy_finals()
    there.ask("bundle", "deploy")
    bundle = there.bundle()
    volume, names = f"dbfs:{bundle['resources']['volumes']['files']['volume_path']}", {k: v.get("value") for k, v in bundle["variables"].items()}
    for source, target in uploads():
        there.upload(source, f"{volume}/{target}")
    jobs.say("databricks: files uploaded and bundle deployed. Running the job")
    began = time.time()
    there.ask("bundle", "run", "refresh")
    jobs.say(f"databricks: the job finished in {(time.time() - began) / 60:.1f} minutes")
    ask = lambda sql: there.query(sql, names["warehouse_id"])
    models, raw = f"{names['catalog']}.{names['schema']}", f"{names['catalog']}.{names['raw_schema']}"
    res = Results.load()
    prove(res, ask(f"select * from {models}.duckdb_comparison"), ask(f"select * from {models}.returns_after_losses"), int(ask(f"select count(*) as n from {raw}.loans")[0]["n"]))
    res.add("databricks.models", sizes["models"], fmt_int(sizes["models"]), "databricks.project", "dbt models that run on both databases")
    res.add("databricks.tests", sizes["tests"], fmt_int(sizes["tests"]), "databricks.project", "dbt data tests that run on both databases")
    res.save()
    jobs.say(f"databricks: {res.text('databricks.tables')} final tables and {res.text('databricks.rows')} rows are the same as DuckDB's, and {res.text('databricks.returns')} returns match the study")
