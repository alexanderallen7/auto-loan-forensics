"""Commits and pushes what the weekly update wrote, and nothing else.

A GitHub runner and a laptop both do it, so either one can find that the other pushed first. The update starts
from the newest copy, commits only its own files, and takes in what was pushed in the meantime. If the same
files changed elsewhere, it stops and says so.
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

OURS = ("live", "site/data", "results/live.json", "RESULTS.md")
TRIES = 3


class NotNow(RuntimeError):
    """The repository is not in a state the update can commit to. The message says what to do."""


def _git(root: Path, *words: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *words], capture_output=True, text=True, encoding="utf-8", errors="replace")


def _must(root: Path, *words: str) -> str:
    got = _git(root, *words)
    if got.returncode:
        raise NotNow(f"git {' '.join(words[:2])} failed: {(got.stderr or got.stdout).strip()}")
    return got.stdout


def version_of(root: Path, folder: str) -> str | None:
    """The last commit that changed a folder. None where it has changes no commit holds, or without git."""
    changed, last = _git(root, "status", "--porcelain", "--", folder), _git(root, "log", "-1", "--format=%h", "--", folder)
    return None if changed.returncode or changed.stdout.strip() else last.stdout.strip() or None


def ready(root: Path) -> None:
    """Refuse to start on top of unfinished work, then catch up with what was pushed."""
    changed = [line[3:] for line in _must(root, "status", "--porcelain").splitlines()]
    if changed:
        raise NotNow(f"Some files have changes that are not committed: {', '.join(changed[:5])}{' and more' if len(changed) > 5 else ''}. Commit them or put them back, then run this again.")
    if _git(root, "rev-parse", "--abbrev-ref", "@{upstream}").returncode:
        raise NotNow("This copy has never been pushed, so there is nowhere to send the update. Push it once with: git push -u origin main")
    _must(root, "pull", "--rebase", "--quiet")


def push(root: Path, message: str, wait: float = 10) -> bool:
    """Commit the update's files and push them. False when nothing is new."""
    _must(root, "add", "--", *(p for p in OURS if (root / p).exists()))
    if not _git(root, "diff", "--cached", "--quiet").returncode:
        return False
    _must(root, "commit", "--quiet", "-m", message)
    for i in range(TRIES):
        sent = _git(root, "push", "--quiet")
        if not sent.returncode:
            return True
        time.sleep(wait * (i > 0))
        got = _git(root, "pull", "--rebase", "--autostash", "--quiet")
        if "CONFLICT" in got.stdout + got.stderr:
            _git(root, "rebase", "--abort")
            raise NotNow("The same files were changed and pushed from somewhere else. This update is committed here and was not pushed. To drop it and start from the pushed copy: git reset --hard @{upstream}")
    raise NotNow(f"The update is committed here and could not be pushed: {sent.stderr.strip()}")
