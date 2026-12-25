"""Registry of every number the README, the site, the Excel file and the Power BI report cite.

Analysis code registers a number with a key, its exact value, the text shown to readers and the
function that produced it. RESULTS.md is generated from the registry, and a build refuses any number
that is not in it.
"""
from __future__ import annotations

import json
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import config


def _clean(value: float, decimals: int) -> float:
    """Round, and turn a negative zero into zero so nothing prints as -0.0.

    An exact half rounds away from zero, which is what the browser does when a chart formats the
    same value. Python's own round() sends halves to the even digit, so 12.25% would read 12.2 in
    RESULTS.md and 12.3 on the page.
    """
    value = float(value)
    if not math.isfinite(value):
        return value
    return float(Decimal(value).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)) + 0.0


def fmt_int(value) -> str:
    return f"{int(_clean(value, 0)):,}"


def fmt_pct(value: float, decimals: int = 1) -> str:
    return f"{_clean(value * 100, decimals):.{decimals}f}%"


def fmt_usd(value: float, decimals: int = 2) -> str:
    value = _clean(value, decimals)
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.{decimals}f}"


def fmt_num(value: float, decimals: int = 1) -> str:
    return f"{_clean(value, decimals):,.{decimals}f}"


def fmt_points(value: float, decimals: int = 1) -> str:
    """A difference between two percentages, in percentage points."""
    return f"{_clean(value * 100, decimals):,.{decimals}f} points"


def fmt_signed(value: float, decimals: int = 2) -> str:
    """The same with a sign. A small difference that would print as zero gets more digits, so a reader sees which side of zero it is on."""
    while decimals < 4 and value and not _clean(value * 100, decimals):
        decimals += 1
    return f"{_clean(value * 100, decimals):+,.{decimals}f} points"


def fmt_big(value: float) -> str:
    """Dollars in words: $1.2 trillion, $345.6 billion, $12.3 million."""
    for size, name in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if abs(value) >= size * 0.9995:
            return f"{'-' if value < 0 else ''}${_clean(abs(value) / size, 1):,.1f} {name}"
    return fmt_usd(value, 0)


TOGETHER = 4          # rows it takes before numbers that repeat get a table of their own
ABOUT = {
    "case": "the two deals the case studies follow", "crosscheck": "late payments counted here against LoanTape's published rates", "data": "what was found, downloaded and checked",
    "databricks": "the same tables on Databricks",
    "deal": "every deal", "excel": "the Excel model", "foresight": "forecasts of a deal's losses made on the day it was sold", "left_out": "deals left out, and why",
    "lender": "every lender program", "live": "the weekly update", "model": "models of which loans would be charged off", "open": "forecasts for deals that are still running",
    "plan": "changes to the analysis plan", "powerbi": "the Power BI report", "pricing": "returns after losses", "rule": "limits fixed in the plan or the code",
    "stress": "how far the answers move without one lender, or with a part of the loss forecast off", "trace": "the search for information from after the sale",
    "validation": "the same work done again in R"}


def in_order(name: str) -> list:
    """A sort key that puts 4% before 10%, and "under 4%" before both."""
    return [not name.startswith("under_"), *(int(part) if i % 2 else part for i, part in enumerate(re.split(r"(\d+)", name)))]


def slug(text: str) -> str:
    """Turn a bin or term label into a piece of a results key."""
    out = str(text).replace(">=", "ge").replace("<=", "le").replace("<", "lt").replace(">", "gt")
    return out.replace("=", ".").replace(" ", "_")


class Results:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.RESULTS_JSON)
        self.entries: dict[str, dict] = {}
        self.merged = False

    def add(self, key: str, value, text: str, source: str, note: str = "") -> str:
        if isinstance(value, float) and math.isnan(value):
            raise ValueError(f"{key}: refusing to register a missing value")
        entry = {"value": value, "text": text, "source": source, "note": note}
        old = self.entries.get(key)
        if old is not None and (old["value"] != value or old["text"] != text):
            raise ValueError(f"{key} registered twice with different values: {old['text']} and {text}")
        self.entries[key] = entry
        return text

    def text(self, key: str) -> str:
        return self._get(key)["text"]

    def value(self, key: str):
        return self._get(key)["value"]

    def newest(self, key: str) -> str:
        """The weekly job's key for a number of the study, when it has a later value for it."""
        return f"live.{key}" if f"live.{key}" in self.entries else key

    def _get(self, key: str) -> dict:
        if key not in self.entries:
            raise KeyError(f"{key} is not in RESULTS")
        return self.entries[key]

    def drop_prefix(self, prefix: str) -> None:
        self.entries = {k: v for k, v in self.entries.items() if not k.startswith(prefix)}

    def save(self) -> None:
        if self.merged:
            raise ValueError("this registry was read from two files and cannot be saved as one")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config.save_text(self.path, json.dumps(self.entries, indent=1, sort_keys=True))

    @classmethod
    def load(cls, path: Path | None = None) -> "Results":
        res = cls(path)
        if res.path.exists():
            res.entries = json.loads(res.path.read_text(encoding="utf-8"))
        return res

    def tables(self, top: str) -> tuple[list[tuple[str, list[str], dict[str, tuple[str, str]]]], list[str]]:
        """One family of numbers in two parts: the ones that repeat row after row (every deal has a
        pool, every rate band a return), as (start of the key, rows, columns), and the keys left over.
        A column whose note differs from row to row is left over, because one line can't explain it."""
        groups: dict[tuple[str, int], dict[tuple[str, str], dict]] = {}
        for key in (k for k in self.entries if k.split(".")[0] == top and k.count(".") >= 2):
            parts = key.split(".")
            head = 1 if len(parts) == 3 else 2
            groups.setdefault((".".join(parts[:head]), len(parts)), {})[".".join(parts[head:-1]), parts[-1]] = self.entries[key]
        out, used = [], set()
        for (head, _), cells in groups.items():
            means: dict[str, set] = {}
            for (_, column), e in cells.items():
                means.setdefault(column, set()).add((e["source"], e["note"]))
            columns = {c: next(iter(m)) for c, m in means.items() if len(m) == 1}
            kept = [(row, c) for row, c in cells if c in columns]
            rows = sorted({row for row, _ in kept}, key=in_order)
            if len(rows) >= TOGETHER and 2 * len(kept) >= len(rows) * len(columns):
                out.append((head, rows, {c: columns[c] for c in sorted(columns, key=in_order)}))
                used |= {f"{head}.{row}.{c}" for row, c in kept}
        return sorted(out, key=lambda t: (in_order(t[0]), len(t[1][0].split(".")))), sorted((k for k in self.entries if k.split(".")[0] == top and k not in used), key=in_order)

    def to_markdown(self) -> str:
        tops = sorted({key.split(".")[0] for key in self.entries})
        count = {top: sum(key.split(".")[0] == top for key in self.entries) for top in tops}
        lines = [
            "# Results",
            "",
            "Every number cited in the README, on the site, in the Excel file and in the Power BI report, with the function that produced it.",
            "This file is generated by `python -m alf results`. Do not edit it by hand.",
            "",
            "Each number has a key. In the wide tables the key is the start in the corner, then the row, then the column: `deal.` and `ford-2020-a` and `.net_loss` make `deal.ford-2020-a.net_loss`.",
            "The exact value behind every number is in [results/results.json](results/results.json), under the same key.",
            "",
            "Keys that start with `live.` are recomputed by the weekly job and change from week to week.",
            "Every other key is a study number and changes only when the study is rerun.",
            "",
            *(f"- [{top}](#{top}): {ABOUT.get(top, 'other numbers')}. {fmt_int(count[top])} number{'s' if count[top] != 1 else ''}." for top in tops),
        ]
        for top in tops:
            tables, single = self.tables(top)
            about = ABOUT.get(top, "other numbers")
            lines += ["", "", f"## {top}", "", f"{about[0].upper()}{about[1:]}."]
            if single:
                lines += ["", "| Key | Shown as | Exact value | Produced by | Note |", "|---|---|---|---|---|"]
                for key in single:
                    e = self.entries[key]
                    exact = f"{e['value']:.6g}" if isinstance(e["value"], float) else str(e["value"])
                    lines.append(f"| `{key}` | {e['text']} | {exact} | `{e['source']}` | {e['note']} |")
            for head, rows, columns in tables:
                lines += ["", f"### {head}", "", *(f"- `.{c}`: {note}, from `{source}`" for c, (source, note) in columns.items()), ""]
                lines += ["| " + " | ".join([f"`{head}.`", *(f"`.{c}`" for c in columns)]) + " |", "|---" * (len(columns) + 1) + "|"]
                lines += ["| " + " | ".join([row, *(self.entries.get(f"{head}.{row}.{c}", {"text": ""})["text"] for c in columns)]) + " |" for row in rows]
        return "\n".join(lines) + "\n"

    def write_markdown(self, path: Path | None = None) -> Path:
        path = Path(path or config.RESULTS_MD)
        config.save_text(path, self.to_markdown())
        return path


def load_all(study: Path | None = None, live: Path | None = None) -> Results:
    """The study's numbers and the weekly job's numbers in one registry, for anything that prints
    them. Each set is written by its own commands, to its own file."""
    res = Results.load(study)
    weekly = Results.load(live or config.LIVE_JSON)
    shared = sorted(set(res.entries) & set(weekly.entries))
    if shared:
        raise ValueError(f"keys in both registries: {', '.join(shared[:5])}")
    res.entries.update(weekly.entries)
    res.merged = True
    return res
