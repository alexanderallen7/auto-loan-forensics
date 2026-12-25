"""Exhibit 103: what each lender says its loan file's columns mean, read once per deal.

Nothing is worked out from these. They were read to check the rules in rules.py and to write docs/data_notes.md.
Some lenders put each remark in an XML note beside an empty field, others in fields of their own.
"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from lxml import etree

from .. import config
from ..sec import zipread as Z
from ..sec.client import NotFound

OUT = config.LAKE / "comments.parquet"
LOOSE = re.compile(rb"&(?!(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]\w*);)")          # an ampersand nobody escaped


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def read(raw: bytes) -> list[str]:
    """The remarks in order, one line each. The parts of one record are joined with a bar."""
    out: list[str] = []

    def walk(node) -> None:
        if node.tag is etree.Comment:
            out.append(_clean(node.text))
        elif isinstance(node.tag, str):
            if len(node) and all(isinstance(k.tag, str) and not len(k) for k in node):
                out.append(" | ".join(t for t in (_clean(k.text) for k in node) if t))
                return
            out.append(_clean(node.text))
            for k in node:
                walk(k)
    walk(etree.fromstring(LOOSE.sub(b"&amp;", raw), etree.XMLParser(recover=True, huge_tree=True)))
    return [t for t in out if t]


def pick(entries: list[Z.Entry]) -> list[Z.Entry]:
    """The .xml files that are not the loan file."""
    loans = Z.pick_loans(entries)
    return [e for e in entries if e.name.lower().endswith(".xml") and e not in loans]


def launch(filings: pd.DataFrame, sold: dict[str, dt.date]) -> pd.DataFrame:
    """For each deal, its newest loan filing made by the day of the sale, or its first when there was none by then."""
    f = filings[filings.form.str.startswith("ABS-EE") & filings.deal.isin(list(sold))].drop_duplicates("accession").sort_values(["deal", "filed", "accession"])
    out = []
    for deal, rows in f.groupby("deal"):
        early = rows[rows.filed <= sold[deal]]
        out.append(early.iloc[-1] if len(early) else rows.iloc[0])
    return pd.DataFrame(out).reset_index(drop=True)


def _one(client, row) -> list[dict]:
    flat = row.accession.replace("-", "")
    got, _ = Z.fetch_loans(client, f"edgar/data/{row.cik}/{flat}/{row.accession}.zip", pick)
    return [{"deal": row.deal, "accession": row.accession, "filed": row.filed, "file": e.name, "place": i, "text": text}
            for e, raw in got for i, text in enumerate(read(b"".join(Z.unpack(raw, e))))]


def run(client, filings: pd.DataFrame, sold: dict[str, dt.date], say=print) -> pd.DataFrame:
    have = pd.read_parquet(OUT) if OUT.exists() else pd.DataFrame(columns=["deal"])
    todo, missed, new = launch(filings, {d: s for d, s in sold.items() if d not in set(have.deal)}), [], []

    def one(row):
        try:
            return row.deal, _one(client, row), None
        except (NotFound, Z.BadZip) as err:
            return row.deal, [], f"{type(err).__name__}: {err}"
    with ThreadPoolExecutor(4) as pool:
        for deal, rows, wrong in pool.map(one, todo.itertuples()):
            new += rows
            if wrong or not rows:
                missed.append(f"{deal} ({wrong or 'no comments file'})")
    out = pd.concat([have, pd.DataFrame(new)], ignore_index=True) if new else have
    out.to_parquet(OUT, index=False)
    say(f"comments: {out.deal.nunique()} deals, {len(out):,} remarks. {len(missed)} without any: {', '.join(missed[:12])}")
    return out
