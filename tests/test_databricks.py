"""The Databricks side, checked without a workspace."""
import json
import re
from pathlib import Path

import pytest
import yaml

from alf import config
from alf import databricks as D
from alf.results import Results

FOLDER = config.ROOT / "databricks"
marts = sorted(p.stem for p in (config.ROOT / "dbt" / "models" / "marts").glob("*.sql"))
sources = {t["name"] for t in yaml.safe_load((config.ROOT / "dbt" / "models" / "staging" / "_sources.yml").read_text(encoding="utf-8"))["sources"][0]["tables"]}
job = yaml.safe_load((FOLDER / "refresh.job.yml").read_text(encoding="utf-8"))["resources"]["jobs"]["refresh"]


def test_every_final_table_is_compared_with_duckdb():
    named = re.search(r"array\(([^)]*)\)", (FOLDER / "compare.sql").read_text(encoding="utf-8")).group(1)
    assert sorted(re.findall(r"'(\w+)'", named)) == marts and len(marts) == 11


def test_every_table_dbt_starts_from_is_loaded():
    assert set(re.findall(r":raw_schema \|\| '\.(\w+)'\) comment", (FOLDER / "load.sql").read_text(encoding="utf-8"))) == sources


def test_the_job_loads_then_builds_then_compares():
    order = {t["task_key"]: [d["task_key"] for d in t.get("depends_on", [])] for t in job["tasks"]}
    assert order == {"load": [], "dbt": ["load"], "compare": ["dbt"], "returns": ["compare"]}
    assert not re.search(r"cluster", (FOLDER / "refresh.job.yml").read_text(encoding="utf-8")), "Free Edition runs on serverless only"


def test_the_job_installs_the_same_dbt_as_the_laptop():
    pinned = set((config.ROOT / "requirements-dbt.txt").read_text(encoding="utf-8").split())
    assert set(job["environments"][0]["spec"]["dependencies"]) <= pinned


@pytest.mark.parametrize("path", [p for p in [config.ROOT / "databricks.yml", *FOLDER.glob("*")] if p.is_file()], ids=lambda p: p.name)
def test_no_workspace_address_or_person_is_written_down(path):
    text = path.read_text(encoding="utf-8")
    assert not re.search(r"databricks\.com|dbc-|/Users/|@\w+\.\w+", text)


@pytest.mark.parametrize("name", ["load.sql", "compare.sql", "returns.sql"])
def test_no_doubled_quotes(name):
    """DuckDB reads 'deal''s' as deal's. Databricks reads it as two strings side by side: deals."""
    assert "''" not in (FOLDER / name).read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------- the dashboard
dashboard = json.loads((FOLDER / "auto_loans.lvdash.json").read_text(encoding="utf-8"))
widgets = [(p["name"], w) for p in dashboard["pages"] for w in p["layout"]]
charts = [(page, w["widget"]) for page, w in widgets if "spec" in w["widget"] and not w["widget"]["spec"]["widgetType"].startswith("filter")]


def used(spec) -> set[str]:
    """Every field name a widget draws."""
    if isinstance(spec, dict):
        return {spec["fieldName"]} if "fieldName" in spec else set().union(*map(used, spec.values()))
    return set().union(*map(used, spec)) if isinstance(spec, list) else set()


def test_the_dashboard_reads_final_tables_by_their_bare_names():
    made_by_the_job = {"returns_after_losses", "duckdb_comparison"}
    for d in dashboard["datasets"]:
        read = set(re.findall(r"\b(?:from|join)\s+([\w.]+)", "".join(d["queryLines"])))
        assert read and read <= set(marts) | made_by_the_job, d["name"]


@pytest.mark.parametrize("page, widget", charts, ids=lambda x: x["name"] if isinstance(x, dict) else x)
def test_every_widget_asks_for_the_fields_it_draws(page, widget):
    assert used(widget["spec"]["encodings"]) == {f["name"] for f in widget["queries"][0]["query"]["fields"]}


@pytest.mark.parametrize("page", dashboard["pages"], ids=lambda p: p["name"])
def test_a_page_has_no_gaps(page):
    taken = [(x, y) for w in page["layout"] for x in range(w["position"]["x"], w["position"]["x"] + w["position"]["width"]) for y in range(w["position"]["y"], w["position"]["y"] + w["position"]["height"])]
    assert len(taken) == len(set(taken)) and set(taken) == {(x, y) for x in range(12) for y in range(max(y for _, y in taken) + 1)}
    assert page["layoutVersion"] == "GRID_V1"


def test_the_dashboard_says_which_loans_these_are():
    assert "chose to sell" in json.dumps(dashboard["pages"][0]) and "\u2014" not in json.dumps(dashboard, ensure_ascii=False)


def test_nobody_reads_the_tables_through_someone_elses_sign_in():
    told = yaml.safe_load((FOLDER / "auto_loans.dashboard.yml").read_text(encoding="utf-8"))["resources"]["dashboards"]["auto_loans"]
    assert told["embed_credentials"] is False and (FOLDER / told["file_path"]).exists()


# ----------------------------------------------------------------------- python -m alf databricks
def test_every_table_dbt_starts_from_is_uploaded_and_the_database_file_is_not():
    plan = D.uploads(Path("warehouse"))
    assert {target.split("/")[0].removesuffix(".parquet") for _, target in plan} == sources | {"duckdb"}
    assert not [s for s, _ in plan if s.suffix == ".duckdb"]


def registry(**more) -> Results:
    res = Results()
    for key, value in {"data.loans": 29_891_783, "pricing.all.return": 0.0773, "pricing.all.charged": 0.1129, "pricing.rate.under_4%.return": 0.0314, "pricing.rate.under_4%.charged": 0.0323, **more}.items():
        res.add(key, value, str(value), "test", "")
    return res


def answers(**change) -> dict:
    """What the warehouse says when everything is right."""
    same = [{"table_name": m, "rows_databricks": "10", "rows_duckdb": "10", "only_in_databricks": "0", "only_in_duckdb": "0"} for m in marts]
    back = [{"grouped_by": "All loans", "name": "All loans", "charged": "0.1129", "kept": "0.0773"}, {"grouped_by": "Interest rate", "name": "under 4%", "charged": "0.0323", "kept": "0.0314"}]
    return {"tables": same, "returns": back, "loans": 29_891_783} | change


def test_what_matches_is_registered():
    res = registry()
    D.prove(res, **answers())
    said = {k: e["value"] for k, e in res.entries.items() if k.startswith("databricks.")}
    assert said["databricks.tables"] == 11 and said["databricks.rows"] == 110 and said["databricks.rows_apart"] == 0
    assert said["databricks.loans"] == 29_891_783 and said["databricks.returns"] == 2


@pytest.mark.parametrize("change, says", [
    ({"tables": answers()["tables"][1:]}, marts[0]),
    ({"tables": [answers()["tables"][0] | {"only_in_duckdb": "1"}, *answers()["tables"][1:]]}, marts[0]),
    ({"returns": [answers()["returns"][0], answers()["returns"][1] | {"kept": "0.0414"}]}, "under 4%"),
    ({"returns": answers()["returns"][:1] + [answers()["returns"][1] | {"name": "over the moon"}]}, "over the moon"),
    ({"loans": 29_891_782}, "loans")], ids=["a table missing", "a row apart", "a return apart", "a group the study lacks", "a loan missing"])
def test_the_command_stops_on(change, says):
    res = registry()
    with pytest.raises(SystemExit, match=re.escape(says)):
        D.prove(res, **answers(**change))
    assert not [k for k in res.entries if k.startswith("databricks.")]


def test_it_says_what_to_do_when_the_tool_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(D.shutil, "which", lambda name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with pytest.raises(SystemExit, match="databricks"):
        D.tool()
