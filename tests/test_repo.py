"""The weekly update's commit and push, on throwaway repositories. Nothing here touches a real one."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from alf import cli, repo, results, sitebuild, update


def git(folder, *words) -> str:
    return subprocess.run(["git", "-C", str(folder), *words], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def write(folder, name: str, text: str) -> None:
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def two(tmp_path):
    """A repository on a server and two copies of it: the one that runs the update, and another computer."""
    server, here, there = tmp_path / "server.git", tmp_path / "here", tmp_path / "there"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(server)], check=True)
    for i, copy in enumerate((here, there)):
        subprocess.run(["git", "clone", "-q", "-c", "core.autocrlf=false", str(server), str(copy)], check=True, capture_output=True)
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
            git(copy, "config", key, value)
        if i == 0:
            git(copy, "checkout", "-q", "-B", "main")
            for name in ("live/state.csv", "site/data/open.json", "results/live.json", "RESULTS.md", "README.md"):
                write(copy, name, "first\n")
            git(copy, "add", "."), git(copy, "commit", "-qm", "First"), git(copy, "push", "-q", "-u", "origin", "main")
    return SimpleNamespace(server=server, here=here, there=there)


def names(folder, commit: str = "HEAD") -> set[str]:
    return set(git(folder, "show", "--name-only", "--format=", commit).splitlines())


def test_only_the_files_the_update_writes_are_committed_and_pushed(two):
    repo.ready(two.here)
    for name in ("live/state.csv", "live/new.csv", "site/data/open.json", "results/live.json", "RESULTS.md", "README.md", "notes.txt"):
        write(two.here, name, "second\n")
    assert repo.push(two.here, "Weekly update, January 23, 2027: 48 filings, 45 new forecasts")
    assert names(two.server, "main") == {"live/state.csv", "live/new.csv", "site/data/open.json", "results/live.json", "RESULTS.md"}
    assert git(two.server, "log", "-1", "--format=%s", "main").startswith("Weekly update") and git(two.here, "status", "--porcelain") == "M README.md\n?? notes.txt"


def test_nothing_new_makes_no_commit(two):
    repo.ready(two.here)
    assert not repo.push(two.here, "Weekly update") and git(two.server, "rev-list", "--count", "main") == "1"


def test_changes_that_are_not_committed_stop_it_before_it_starts(two):
    write(two.here, "README.md", "half done\n")
    with pytest.raises(repo.NotNow, match="README.md"):
        repo.ready(two.here)


def test_it_starts_from_what_another_computer_pushed(two):
    git(two.there, "pull", "-q")
    write(two.there, "live/state.csv", "from there\n")
    git(two.there, "commit", "-qam", "Update from there"), git(two.there, "push", "-q")
    repo.ready(two.here)
    assert (two.here / "live/state.csv").read_text(encoding="utf-8") == "from there\n"


def test_a_push_from_another_computer_in_the_meantime_is_taken_in(two):
    repo.ready(two.here)
    git(two.there, "pull", "-q")
    write(two.there, "README.md", "from there\n")
    git(two.there, "commit", "-qam", "Words"), git(two.there, "push", "-q")
    write(two.here, "live/state.csv", "second\n")
    assert repo.push(two.here, "Weekly update", wait=0)
    assert git(two.server, "log", "--format=%s", "main").splitlines() == ["Weekly update", "Words", "First"]


def test_the_same_files_changed_elsewhere_stop_the_push_and_lose_nothing(two):
    repo.ready(two.here)
    git(two.there, "pull", "-q")
    write(two.there, "live/state.csv", "from there\n")
    git(two.there, "commit", "-qam", "Update from there"), git(two.there, "push", "-q")
    write(two.here, "live/state.csv", "from here\n")
    with pytest.raises(repo.NotNow, match="same files"):
        repo.push(two.here, "Weekly update", wait=0)
    assert (two.here / "live/state.csv").read_text(encoding="utf-8") == "from here\n" and git(two.here, "status", "--porcelain") == "" and "rebase" not in git(two.here, "status")
    assert git(two.server, "log", "-1", "--format=%s", "main") == "Update from there"


def test_a_server_that_does_not_answer_is_not_called_a_conflict(two):
    repo.ready(two.here)
    write(two.here, "live/state.csv", "second\n")
    git(two.here, "remote", "set-url", "origin", str(two.server) + "-gone")
    with pytest.raises(repo.NotNow, match="could not be pushed"):
        repo.push(two.here, "Weekly update", wait=0)


def test_the_version_of_some_code_is_the_last_commit_that_changed_it(two, tmp_path):
    write(two.here, "src/a.py", "1\n"), git(two.here, "add", "."), git(two.here, "commit", "-qm", "Code")
    code = git(two.here, "rev-parse", "--short", "HEAD")
    write(two.here, "README.md", "later\n"), git(two.here, "commit", "-qam", "Words")
    assert repo.version_of(two.here, "src") == code != git(two.here, "rev-parse", "--short", "HEAD")
    write(two.here, "src/a.py", "2\n")
    assert repo.version_of(two.here, "src") is None                      # changed since, so no commit holds it
    assert repo.version_of(tmp_path / "nowhere", "src") is None


def test_a_copy_that_was_never_pushed_says_what_to_do(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    with pytest.raises(repo.NotNow, match="git push -u origin main"):
        repo.ready(tmp_path)


# ------------------------------------------------------------------------------------- the command
@pytest.fixture
def steps(monkeypatch, tmp_path):
    """What the command does, in order, with every part replaced by a note."""
    seen, got = [], SimpleNamespace(outcome=update.Outcome(read=48, forecasts=45), stop=None)
    monkeypatch.setattr(repo, "ready", lambda root: seen.append("ready")), monkeypatch.setattr(repo, "push", lambda root, message, **k: seen.append(message) or True)
    monkeypatch.setattr(results, "load_all", lambda: SimpleNamespace(write_markdown=lambda: seen.append("results")))
    monkeypatch.setattr(update, "Client", lambda: "client")
    monkeypatch.setattr(update, "run", lambda client, today, again=False, say=print: seen.append(f"run {again}") or got.outcome)

    def build(**k):
        seen.append("site")
        if got.stop:
            raise got.stop
    monkeypatch.setattr(sitebuild, "build", build)
    monkeypatch.setattr(update, "today", lambda: __import__("datetime").date(2027, 1, 23))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out.txt"))
    got.seen, got.out = seen, tmp_path / "out.txt"
    return got


def test_the_update_builds_the_site_and_leaves_the_commit_to_you(steps):
    cli.main(["update"])
    assert steps.seen == ["run False", "results", "site"]


def test_the_update_can_commit_and_push_once_the_site_has_passed_its_checks(steps):
    cli.main(["update", "--push", "--again"])
    assert steps.seen == ["ready", "run True", "results", "site", "Weekly update, January 23, 2027: 48 filings, 45 new forecasts"]
    assert steps.out.read_text(encoding="utf-8") == "fine=true\n"


def test_one_filing_is_written_as_one(steps):
    steps.outcome = update.Outcome(read=1, forecasts=1, trouble=["a"] * 5)
    cli.main(["update", "--push"])
    assert steps.seen[-1] == "Weekly update, January 23, 2027: 1 filing, 1 new forecast" and steps.out.read_text(encoding="utf-8") == "fine=false\n"


def test_a_site_that_fails_its_checks_is_not_pushed(steps, capsys):
    steps.stop = sitebuild.SiteError("site build refused:\n  open.html: a loose number")
    with pytest.raises(SystemExit) as stop:
        cli.main(["update", "--push"])
    assert steps.seen[-1] == "site" and "loose number" in str(stop.value) and "git restore live site/data results/live.json RESULTS.md" in str(stop.value)


def test_no_answer_from_the_sec_is_said_plainly(steps, monkeypatch):
    def silent(*a, **k):
        raise update.NoAnswer("the SEC's index did not come down")
    monkeypatch.setattr(update, "run", silent)
    with pytest.raises(SystemExit) as stop:
        cli.main(["update", "--push"])
    assert "did not come down" in str(stop.value) and steps.seen == ["ready"]
