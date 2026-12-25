"""The two GitHub workflows, read as files: the commands exist, and only the weekly job may ask the SEC."""
from __future__ import annotations

import re
import subprocess
import sys

import pytest
import yaml

from alf import cli, config

FOLDER = config.ROOT / ".github" / "workflows"
FILES = {p.stem: p.read_text(encoding="utf-8") for p in FOLDER.glob("*.yml")}


def steps(name: str) -> list[dict]:
    return [s for job in yaml.safe_load(FILES[name])["jobs"].values() for s in job["steps"]]


@pytest.mark.parametrize("name", FILES)
def test_every_command_in_a_workflow_is_one_this_project_has(name):
    asked = re.findall(r"python -m alf (\w+)", "\n".join(s.get("run", "") for s in steps(name)))
    assert asked and set(asked) <= set(cli.STEPS)


def test_ci_never_asks_the_sec():
    commands = "\n".join(s.get("run", "") for s in steps("ci"))
    assert "SEC_CONTACT" not in str(yaml.safe_load(FILES["ci"])) and re.findall(r"python -m alf (\w+)", commands) == ["site"]


def test_the_weekly_job_runs_once_a_week_and_can_push():
    job = yaml.safe_load(FILES["weekly-update"])
    when = job[True]["schedule"][0]["cron"].split()                                  # YAML reads the word "on" as true
    assert when[2:4] == ["*", "*"] and when[4].isdigit() and job["permissions"] == {"contents": "write"}
    runs = [s for s in steps("weekly-update") if "alf update" in s.get("run", "")]
    assert len(runs) == 1 and runs[0]["run"].strip() == "python -m alf update --push" and runs[0]["env"] == {"SEC_CONTACT": "${{ secrets.SEC_CONTACT }}"}


def test_the_versions_the_results_were_made_with_are_written_down():
    """Both workflows install them, so a new release of a package can't break an unattended run."""
    pinned = {line.split("==")[0].lower().replace("_", "-") for line in (config.ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines() if "==" in line}
    needed = re.findall(r'"([A-Za-z0-9_.-]+)[^"]*"', re.search(r"dependencies = \[(.*?)\]\n", (config.ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.S).group(1))
    assert {n.lower() for n in needed} <= pinned and all("-c constraints.txt" in FILES[f] for f in FILES)


def test_the_site_and_the_weekly_job_load_no_model_packages():
    """They only read stored results, so a problem with a model package can't stop them."""
    look = "import sys, alf.update, alf.sitebuild; print([m for m in ('lightgbm', 'sklearn', 'statsmodels', 'matplotlib', 'xlsxwriter') if m in sys.modules])"
    got = subprocess.run([sys.executable, "-c", look], capture_output=True, text=True, env=None, cwd=config.ROOT / "src")
    assert got.stdout.strip() == "[]", got.stderr
