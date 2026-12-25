"""README.md and the validation report, made from docs/templates so that every number in them comes from the registry.

A template prints a registered number with `r('key')`. A number typed into a template is refused, unless it is part
of a name or a date, or is marked `cited('...')` because it belongs to the source the sentence names.
"""
from __future__ import annotations

import re
from pathlib import Path

from jinja2 import Environment, StrictUndefined

from . import config, sitebuild
from .results import Results

TEMPLATES = config.ROOT / "docs" / "templates"
PAPERS = {config.ROOT / "README.md": TEMPLATES / "README.md", config.ROOT / "docs" / "model_validation.md": TEMPLATES / "model_validation.md",
          config.ROOT / "docs" / "databricks" / "README.md": TEMPLATES / "databricks.md"}
LONGEST = 2_000                                   # words in the validation report, about four printed pages
ON, OFF = "\ue000", "\ue001"                      # around a number that may be there, until the check is done
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
OUTLINE = re.compile(r"^(?:#+ |\s*)\d+\. ")       # "## 2. Data" and "2. " in a list


def words(text: str) -> int:
    """How many words a paper has. The bars of a table and the marks of a heading are not words."""
    return sum(any(c.isalnum() for c in w) for w in text.split())


def loose_numbers(text: str) -> list[str]:
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        bare = re.sub(f"{ON}.*?{OFF}|`[^`]*`|\\]\\([^)]*\\)", " ", OUTLINE.sub("", line))
        out += [f"{found!r} is typed in, in: {line.strip()[:80]!r}" for found in sitebuild.NUMBER.findall(sitebuild._strip_allowed(bare))]
    return out


def render(template: Path, res: Results) -> str:
    env = Environment(undefined=StrictUndefined, autoescape=False, trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    marked = lambda text: f"{ON}{text}{OFF}"
    env.globals.update(r=lambda key: marked(res.text(key)), v=res.value, has=lambda key: key in res.entries, cited=marked, holds=sitebuild.holds, site=sitebuild.SITE)
    text = env.from_string(Path(template).read_text(encoding="utf-8")).render()
    wrong = loose_numbers(text) + sitebuild.style_problems(text)
    if wrong:
        raise sitebuild.SiteError(f"{Path(template).name} refused:\n  " + "\n  ".join(wrong))
    return text.replace(ON, "").replace(OFF, "")


def check(text: str, folder: Path, coming=()) -> None:
    """Every link to a file has to lead to one, or to a paper that is about to be written."""
    coming = {Path(p).resolve() for p in coming}
    there = lambda path: path.exists() or path.resolve() in coming
    gone = [t for t in LINK.findall(text) if not t.startswith(("http://", "https://", "#", "mailto:")) and not there(Path(folder) / t.split("#")[0])]
    if gone:
        raise sitebuild.SiteError("links to files that are not there: " + ", ".join(gone))


def build(res: Results, log=print) -> None:
    """Nothing is written unless every paper passes."""
    texts = {paper: render(template, res) for paper, template in PAPERS.items()}
    for paper, text in texts.items():
        check(text, paper.parent, coming=PAPERS)
    for paper, text in texts.items():
        config.save_text(paper, text)
        log(f"papers: {paper.name}, {words(text):,} words")
