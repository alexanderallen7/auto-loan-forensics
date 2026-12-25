"""The command line and the build have to list the same steps."""
from __future__ import annotations

import argparse

import pytest

from alf import build, cli


def test_every_step_of_the_study_has_a_command_in_the_same_order():
    assert [name for name, run in cli.STEPS.items() if run is cli.study] == list(build.STEPS)


@pytest.mark.parametrize("first, then", [("deals", "bonds"), ("bonds", "pricing"), ("cubes", "pricing"), ("models", "evidence"), ("models", "foresight"), ("foresight", "stress"), ("foresight", "sitedata"), ("ahead", "sitedata"),
                                         ("bonds", "excel"), ("sitedata", "excel"), ("warehouse", "marts"), ("marts", "results"), ("results", "papers"), ("figures", "papers"), ("papers", "site")])
def test_a_step_comes_after_the_one_whose_files_it_reads(first, then):
    order = list(build.STEPS)
    assert order.index(first) < order.index(then)


def test_the_help_says_what_every_step_does(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    said = {line.split()[0]: line.split(maxsplit=1)[1] for line in capsys.readouterr().out.split("steps:")[1].splitlines() if line.strip()}
    assert list(said) == list(cli.STEPS)
    assert min(len(words.split()) for words in said.values()) >= 3


def test_the_build_runs_the_steps_in_order(monkeypatch):
    seen = []
    monkeypatch.setattr(build, "STEPS", {name: lambda args, name=name: seen.append(name) for name in ("deals", "cubes", "site")})
    build.everything(None)
    assert seen == ["deals", "cubes", "site"]


def test_a_full_run_reads_the_lenders_notes_once_the_day_of_each_sale_is_known(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "STEPS", {name: lambda args, name=name: seen.append(name) for name in cli.STEPS}), monkeypatch.setattr(build, "everything", lambda args: seen.append("the study"))
    cli.everything(argparse.Namespace())
    assert seen[-4:] == ["check", "deals", "comments", "the study"]
