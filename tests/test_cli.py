"""The command line and the build have to list the same steps."""
from __future__ import annotations

from alf import build, cli


def test_every_step_of_the_study_has_a_command_in_the_same_order():
    assert [name for name, run in cli.STEPS.items() if run is cli.study] == list(build.STEPS)


def test_the_build_runs_the_steps_in_order(monkeypatch):
    seen = []
    monkeypatch.setattr(build, "STEPS", {name: lambda args, name=name: seen.append(name) for name in ("deals", "cubes", "site")})
    build.everything(None)
    assert seen == ["deals", "cubes", "site"]
