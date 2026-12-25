"""Build the static site, and refuse any number that is not in the results registry.

Rules enforced on every built page:
  - a number in prose must sit in a span produced by r('key'), and the span's text must equal the
    registered text for that key. now('key') does the same with the weekly job's value, when it has a later one;
  - any other number in visible text must be structural (a year, a form's name, a deal's name) or sit
    inside an element with class "example" (made up, or a definition) or "cited" (someone else's, linked);
  - no em or en dashes, no claim to beat a market, and none of the words the plan rules out about lenders;
  - a heading that makes a claim in words names the numbers that have to back it (`holds`);
  - the numbers in the chart files must agree with the registry, and no group smaller than 30 loans may be in them.
Charts are drawn in the browser from JSON written by alf.sitedata, which reads the same tables.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup, escape

from . import config, sitedata
from .results import Results, load_all, slug

SITE = {
    "name": "Auto Loan Forensics",
    "author": "Alex Allen",
    "repo": "https://github.com/alexanderallen7/auto-loan-forensics",
    "url": "https://alexanderallen7.github.io/auto-loan-forensics/",
    "preview_alt": "What lenders charged on car loans, what unpaid loans took away and what was left, beside a 2-year Treasury note.",
}


@dataclass
class Page:
    name: str
    title: str
    template: str = ""
    context: dict = field(default_factory=dict)

    def __post_init__(self):
        self.template = self.template or self.name


# The menu: a page, or a group of pages under one name.
NAV = [
    ("rates.html", "Did the rate cover it?"),
    ("lenders.html", "Lenders"),
    ("deals.html", "Deals"),
    ("Case studies", [("exeter-2022-1.html", "Exeter 2022-1"), ("santander-2022-1.html", "Santander Drive 2022-1")]),
    ("Models", [("model.html", "Which loans go bad?"), ("forecasts.html", "Four loss forecasts"), ("open.html", "Open deals")]),
    ("About", [("primer.html", "Primer"), ("methods.html", "Methods"), ("downloads.html", "Downloads")]),
]

# Numbers that describe the structure of the data or the document, not a result.
ALLOWED = [
    r"\b\d{4}-\d{2}-\d{2}\b",                      # ISO dates
    r"\b20\d\d-(?:[A-Z]{0,2}\d{1,2}|[A-Z])\b",      # a deal's name: 2022-1, 2021-N3, 2024-A
    r"\b20[12]\d\b",                               # years
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}\b",
    r"\bForms? 10-[DK](?:/A)?\b", r"\b10-D(?:/A)?\b", r"\b424B\d?\b", r"\bExhibits? (?:99|102|103)\b",
    r"\b(?:24|36)(?:[- ]months?| and 36 months)\b", r"\bmonths? (?:12|24|36)(?: and 36)?\b", r"\b36-month\b",    # the two horizons
    r"\b(?:30|60)(?: or more)? days\b", r"\b60-day\b", r"\b2-year\b", r"\b95% intervals?\b",
    r"\b1 to 29\b", r"\b30 to 59\b", r"\bof (?:every )?100 loans\b", r"\b100 loans\b", r"\bper \$10,000\b", r"\bevery \$10,000\b",
    r"\bSR (?:26-2|11-7)\b", r"\bCC BY 4\.0\b", r"\b[dD]3\b",
]
NUMBER = re.compile(r"-?\$?\d[\d,]*(?:\.\d+)?%?")
BANNED = [("\u2014", "em dash"), ("\u2013", "en dash"), ("beats the market", "claim"), ("beat the market", "claim"), ("predatory", "loaded word"), ("reckless", "loaded word"),
          (" hid ", "loaded word")]
MORE_BANNED = config.ROOT / "private" / "words.txt"       # one word or phrase a line, on the machine where the text is written


class SiteError(Exception):
    pass


def number_span(res: Results, key: str) -> Markup:
    text = str(res.text(key))
    cls = "n" if len(text) <= 24 else "n long"          # short figures never break across lines
    return Markup(f'<span class="{cls}" data-k="{escape(key)}">{escape(text)}</span>')


def count_span(res: Results, key: str, total_key: str) -> Markup:
    """A count out of a total, as a reader would say it: "all 7", "4 of the 7" or "none of the 7"."""
    count, total = res.value(key), res.value(total_key)
    if count == total:
        return Markup("all ") + number_span(res, key)
    if count == 0:
        return Markup("none of the ") + number_span(res, total_key)
    return number_span(res, key) + Markup(" of the ") + number_span(res, total_key)


def holds(true: bool, claim: str) -> str:
    """For a heading that says something in words. The build stops when the numbers no longer back it."""
    if not true:
        raise SiteError(f"a page says {claim!r} and the numbers do not")
    return ""


def _strip_allowed(text: str) -> str:
    for pattern in ALLOWED:
        text = re.sub(pattern, " ", text)
    return text


class _Walker(HTMLParser):
    """Collects visible text outside number spans, and each number span with its key."""

    VOID = {"br", "img", "hr", "meta", "link", "input", "source", "col", "wbr", "area", "base", "embed", "track"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str]] = []      # (tag, mode)
        self.loose: list[str] = []
        self.spans: list[dict] = []

    def _mode(self) -> str:
        for _, mode in reversed(self.stack):
            if mode != "text":
                return mode
        return "text"

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            return
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        mode = "text"
        if tag in ("script", "style", "svg", "template") or {"example", "cited"} & set(classes):
            mode = "skip"
        elif tag == "span" and "n" in classes:
            mode = "span"
            self.spans.append({"key": a.get("data-k"), "text": ""})
        self.stack.append((tag, mode))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        mode = self._mode()
        if mode == "text":
            self.loose.append(data)
        elif mode == "span":
            self.spans[-1]["text"] += data


def check_html(html: str, res: Results) -> list[str]:
    walker = _Walker()
    walker.feed(html)
    problems = []
    for span in walker.spans:
        key = span["key"]
        if key not in res.entries:
            problems.append(f"span cites {key!r}, which is not in RESULTS")
        elif span["text"] != res.entries[key]["text"]:
            problems.append(f"span for {key} shows {span['text']!r}, RESULTS has {res.entries[key]['text']!r}")
    for chunk in walker.loose:
        for token in NUMBER.findall(_strip_allowed(chunk)):
            problems.append(f"number {token!r} is not from RESULTS (in: {chunk.strip()[:70]!r})")
    return problems


def check_text(text: str, res: Results) -> list[str]:
    """For Markdown such as the README: every number must match a registered text or be structural."""
    known = set()
    for entry in res.entries.values():
        known.update(NUMBER.findall(str(entry["text"])))
    problems, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or line.startswith("    ") or line.lstrip().startswith(("![", "|---")):
            continue
        for token in NUMBER.findall(_strip_allowed(re.sub(r"`[^`]*`|\]\([^)]*\)", " ", line))):
            token = token.rstrip(",")                  # a comma after the last digit is punctuation
            if token not in known and token.strip("$%") not in known:
                problems.append(f"number {token!r} is not from RESULTS (in: {line.strip()[:70]!r})")
    return problems


def style_problems(text: str) -> list[str]:
    low = text.lower()
    more = [(w.strip().lower(), "kept out") for w in MORE_BANNED.read_text(encoding="utf-8").splitlines() if w.strip()] if MORE_BANNED.exists() else []
    broken = ["a number's tag inside an attribute: use t() there"] if re.search(r'<meta[^>]*<span', text) else []
    return [f"{name}: {needle!r}" for needle, name in BANNED + more if needle in low] + broken


def in_words(day: str | dt.date) -> str:
    """December 24, 2026"""
    day = dt.date.fromisoformat(str(day)[:10])
    return f"{day:%B} {day.day}, {day.year}"


def environment(res: Results, src: Path) -> Environment:
    env = Environment(loader=FileSystemLoader(str(src / "templates")), undefined=StrictUndefined, autoescape=True, trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    env.globals.update(r=lambda key: number_span(res, key), of=lambda key, total: count_span(res, key, total), now=lambda key: number_span(res, res.newest(key)), has=lambda key: key in res.entries, v=lambda key: res.value(key), t=lambda key: str(res.text(key)), holds=holds, slug=slug, site=SITE,
                       repo=lambda path: f"{SITE['repo']}/blob/main/{path}")
    env.filters["in_words"] = in_words
    return env


def render_markdown(path: Path) -> Markup:
    import markdown
    return Markup(markdown.markdown(path.read_text(encoding="utf-8"), extensions=["tables", "md_in_html", "sane_lists"]))


def split_title(html: Markup) -> tuple[str, Markup]:
    """A rendered document's first heading as plain text, and the document without it."""
    found = re.match(r"\s*<h1>(.*?)</h1>\s*", str(html), flags=re.S)
    if not found:
        raise SiteError("the document has no title")
    return re.sub(r"<[^>]+>", "", found.group(1)), Markup(str(html)[found.end():])


def tree_version(*folders: Path) -> str:
    """Short hash of every file under the folders. Asset links carry it so browsers drop stale copies."""
    h = hashlib.sha256()
    for folder in folders:
        for f in sorted(p for p in Path(folder).rglob("*") if p.is_file()):
            h.update(f.relative_to(folder).as_posix().encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:10]


def pages(data: Path) -> list[Page]:
    """Every page of the site. There is one for each lender in the data."""
    from . import pagedata
    return pagedata.pages(data)


def build(res: Results | None = None, src: Path | None = None, out: Path | None = None, data: Path | None = None, only: list[Page] | None = None, check_data: bool = True, log=print) -> list[str]:
    res = res or load_all()
    src, out = Path(src or config.SITE_SRC), Path(out or config.SITE_OUT)
    data = Path(data or src / "data")
    every = only or pages(data)
    env, version = environment(res, src), tree_version(src / "assets", data)
    rendered, problems = {}, []
    for page in every:
        html = env.get_template(page.template).render(title=page.title, page=page.name, nav=NAV, version=version, **page.context)
        rendered[page.name] = html
        problems += [f"{page.name}: {p}" for p in check_html(html, res) + style_problems(html)]
    problems += [f"{page.name}: link to {link}, which is not a page" for page in every for link in dead_links(rendered[page.name], rendered)]
    from .pagedata import FILES, PICTURES
    shown = {f"pictures/{p.name}": p for p in PICTURES.values() if p.exists()}
    problems += [f"{page.name}: {p}" for page in every for p in bad_pictures(rendered[page.name], set(shown))]
    if check_data:
        problems += [f"site/data: {p}" for p in sitedata.disagreements(res, data) + [f"a group smaller than {config.MIN_GROUP} loans in {w}" for w in sitedata.small_groups(data)]]
    if problems:
        raise SiteError("site build refused:\n  " + "\n  ".join(problems[:60]) + (f"\n  and {len(problems) - 60} more" if len(problems) > 60 else ""))
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(src / "assets", out / "assets")
    if data.exists():
        shutil.copytree(data, out / "data")
    for folder, paths in (("files", [p for p in FILES.values() if p.exists()]), ("pictures", list(shown.values()))):
        for path in paths:
            (out / folder).mkdir(exist_ok=True)
            shutil.copy2(path, out / folder / path.name)
    for name, html in rendered.items():
        config.save_text(out / name, html)
    (out / ".nojekyll").write_text("", encoding="utf-8", newline="\n")
    log(f"site: {len(rendered)} pages written to {out}")
    return list(rendered)


def dead_links(html: str, rendered: dict) -> list[str]:
    """Links to pages of this site that do not exist."""
    links = {re.split(r"[#?]", link)[0] for link in re.findall(r'href="([^":]+\.html[^":]*)"', html)}
    return sorted(link for link in links if link not in rendered)


def bad_pictures(html: str, there: set[str]) -> list[str]:
    """Pictures that are not there, or have no description for someone who can't see them."""
    out = []
    for tag in re.findall(r"<img\b[^>]*>", html):
        src, alt = (re.search(rf'\b{name}="([^"]+)"', tag) for name in ("src", "alt"))
        if src and src.group(1).startswith("pictures/") and src.group(1) not in there:
            out.append(f"{src.group(1)} is not there")
        if not alt:
            out.append(f"a picture without alt text: {tag[:80]}")
    return out


def read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
