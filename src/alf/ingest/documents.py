"""Monthly deal reports (Form 10-D) and prospectuses (Form 424B), kept as plain lines of text.

A filing's .txt holds every document in it. Some lenders attach the whole loan file to the monthly
report, which makes that text hundreds of megabytes long, so reading stops where the loan file starts.
Each table row becomes one line with " | " between its cells.
"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from lxml import etree, html

from .. import config
from ..sec.client import Client
from . import index as ix

REPORTS = config.LAKE / "reports"
PROSPECTUSES = config.LAKE / "prospectuses"
STOP = (b"<TYPE>EX-102", b"<TYPE>EX-103")                              # what a monthly report is read up to
STOP_PROSPECTUS = (*STOP, b"<TYPE>GRAPHIC")
LIMIT = 30_000_000
BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "center", "hr", "body", "blockquote", "dl",
         "dt", "dd", "section", "article", "header", "footer", "tr", "td", "th"}
SKIP = {"script", "style", "head", "title"}
SCHEMA = pa.schema([("deal", pa.string()), ("cik", pa.int64()), ("accession", pa.string()), ("form", pa.string()),
                    ("filed", pa.date32()), ("accepted", pa.timestamp("ms")), ("period", pa.date32()),
                    ("kind", pa.string()), ("name", pa.string()), ("text", pa.string())])


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ").replace("\u200b", "")).strip()


def _join(cells: list[str]) -> str:
    """Cells to one line. A dollar sign, a percent sign or a closing bracket in a cell of its own
    belongs to the number beside it."""
    out: list[str] = []
    opened = ""
    for cell in cells:
        if cell in ("", "$"):
            continue
        if cell in ("(", "$(", "($"):
            opened = "("
            continue
        if out and re.fullmatch(r"[)%]+", cell):
            out[-1] += cell
            continue
        out.append(opened + cell)
        opened = ""
    return " | ".join(out)


def _rows(table, out: list[str]) -> None:
    for tr in table.iterdescendants("tr"):
        if next(tr.iterancestors("table"), None) is not table:
            continue
        cells = []
        for cell in tr:
            if cell.tag not in ("td", "th"):
                continue
            inner = cell.findall(".//table")
            if inner:
                for t in inner:
                    if next(t.iterancestors("table"), None) is table:
                        _rows(t, out)
                continue
            cells.append(_clean(" ".join(cell.itertext())))
        line = _join(cells)
        if line:
            out.append(line)


def _flow(root) -> list[str]:
    out: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        line = _clean("".join(buf))
        buf.clear()
        if line:
            out.append(line)

    def walk(el) -> None:
        if el.text:
            buf.append(el.text)
        for child in el:
            tag = child.tag if isinstance(child.tag, str) else ""
            if tag == "table":
                flush()
                _rows(child, out)
            elif tag == "br":
                flush()
            elif tag in BLOCK:
                flush()
                walk(child)
                flush()
            elif tag == "pre":
                flush()
                out.extend(x for x in map(_clean, "".join(child.itertext()).splitlines()) if x)
            elif tag and tag not in SKIP:
                walk(child)
            if child.tail:
                buf.append(child.tail)

    walk(root)
    flush()
    return out


PLACE = re.compile(r"(left|top)\s*:\s*(-?[\d.]+)")


def _placed(root) -> list[str]:
    """A page built from boxes at fixed positions: words on the same height are one line."""
    words: list[tuple[int, float, float, str]] = []

    def walk(el, page: int, x: float, y: float) -> int:
        style = el.get("style") or ""
        if "relative" in style:
            page, x, y = page + 1, 0.0, 0.0
        elif "absolute" in style:
            at = dict(PLACE.findall(style))
            x, y = x + float(at.get("left", 0)), y + float(at.get("top", 0))
        if el.text and el.text.strip():
            words.append((page, y, x, el.text))
        for child in el:
            if isinstance(child.tag, str) and child.tag not in SKIP:
                page = max(page, walk(child, page, x, y))
        return page

    import sys
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 20_000))
    walk(root, 0, 0.0, 0.0)
    out: list[str] = []
    words.sort(key=lambda w: (w[0], w[1], w[2]))
    i = 0
    while i < len(words):
        page, top = words[i][0], words[i][1]
        row = []
        while i < len(words) and words[i][0] == page and words[i][1] - top < 3:
            row.append(words[i][2:])
            i += 1
        cells, last_end = [], None
        for x, text in sorted(row):
            end = x + 4.4 * len(text)                          # about the width of the words
            if cells and last_end is not None and x - last_end < 9 and not re.match(r"\s*[\d(.]", text):
                cells[-1] += text
            else:
                cells.append(text)
            last_end = end
        line = _join([_clean(c) for c in cells])
        if line:
            out.append(line)
    return out


def lines(markup: str) -> list[str]:
    """The text of one document, a line for each table row or paragraph."""
    if not re.search(r"(?i)<(html|body|div|table|p|font|pre)\b", markup[:20_000]):
        return [x for x in map(_clean, markup.splitlines()) if x]
    parser = html.HTMLParser(recover=True, encoding="utf-8", huge_tree=True, remove_comments=True)
    root = etree.fromstring(markup.encode("utf-8", "replace"), parser)
    if root is None:
        return []
    import sys
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 20_000))
    if len(re.findall(r"position:\s*absolute", markup)) > 150:
        return _placed(root)
    return _flow(root)


def split(body: bytes) -> tuple[dict, list[tuple[str, str, str]]]:
    """The filing's header facts, and each document as (type, file name, contents)."""
    head = body[:body.find(b"</SEC-HEADER>") if b"</SEC-HEADER>" in body[:20_000] else 6000].decode("latin-1")

    def fact(pattern: str) -> str | None:
        m = re.search(pattern, head)
        return m.group(1) if m else None

    facts = {"accepted": fact(r"<ACCEPTANCE-DATETIME>(\d{14})"), "period": fact(r"CONFORMED PERIOD OF REPORT:\s*(\d{8})"),
             "filed": fact(r"FILED AS OF DATE:\s*(\d{8})")}
    docs = []
    for part in body.split(b"<DOCUMENT>")[1:]:
        top = part[:2000].decode("latin-1")
        kind, name = re.search(r"<TYPE>([^\r\n<]+)", top), re.search(r"<FILENAME>([^\r\n<]+)", top)
        at = part.find(b"<TEXT>")
        if not kind or at < 0:
            continue
        inside = part[at + 6:]
        end = inside.rfind(b"</TEXT>")
        inside = inside[:end] if end >= 0 else inside
        try:
            text = inside.decode("utf-8")
        except UnicodeDecodeError:
            text = inside.decode("cp1252", "replace")
        docs.append((kind.group(1).strip(), name.group(1).strip() if name else "", text))
    return facts, docs


def wanted(form: str, kind: str, name: str) -> bool:
    if name.lower().endswith((".pdf", ".xml", ".jpg", ".gif", ".png", ".zip")):
        return False
    # Some filings label the report EX-9 or EX-9.1 instead of EX-99.
    return kind.startswith("424") if form.startswith("424") else kind.startswith(("10-D", "EX-9"))


def _one_by_one(client: Client, row: dict) -> tuple[dict, list[tuple[str, str, str]]]:
    """The same documents from the filing's folder, for when the server cannot send the whole text."""
    folder = f"edgar/data/{row['cik']}/{row['accession'].replace('-', '')}/"
    top = client.get(f"{folder}{row['accession']}-index-headers.html").text.replace("&lt;", "<").replace("&gt;", ">")
    facts, _ = split(top.encode("latin-1", "replace"))
    names = {name.strip(): kind.strip() for kind, name in re.findall(r"<TYPE>([^\r\n<]+).*?<FILENAME>(?:<a[^>]*>)?([^\r\n<]+)", top, re.S)}
    docs = [(kind, name, client.get(folder + name).text) for name, kind in names.items() if wanted(row["form"], kind, name)]
    return facts, docs


def fetch(client: Client, row: dict) -> list[dict]:
    try:
        stop = STOP_PROSPECTUS if row["form"].startswith("424") else STOP
        facts, docs = split(client.head(ix.text_path(row["cik"], row["accession"]), stop, LIMIT))
    except RuntimeError:
        facts, docs = _one_by_one(client, row)
    day = lambda s: dt.datetime.strptime(s, "%Y%m%d").date() if s else None
    out = []
    for kind, name, text in docs:
        if wanted(row["form"], kind, name):
            out.append({"deal": row["deal"], "cik": row["cik"], "accession": row["accession"], "form": row["form"],
                        "filed": row["filed"], "period": day(facts["period"]), "kind": kind, "name": name,
                        "accepted": dt.datetime.strptime(facts["accepted"], "%Y%m%d%H%M%S") if facts["accepted"] else None,
                        "text": "\n".join(lines(text))})
    if not out:
        raise RuntimeError(f"no report found in {row['accession']}")
    return out


def load_deal(deal: str, rows: list[dict], folder: Path, workers: int = 3) -> tuple[int, list[str]]:
    """Fetch a deal's documents that are not stored yet. Returns how many filings were added and any
    that failed."""
    path = folder / f"{deal}.parquet"
    old = pq.read_table(path).cast(SCHEMA) if path.exists() else SCHEMA.empty_table()
    have = set(old["accession"].to_pylist())
    todo = [r for r in rows if r["accession"] not in have]
    if not todo:
        return 0, []
    client = Client()
    got, failed = [], []

    def one(r: dict):
        try:
            return fetch(client, r)
        except Exception as err:                               # noted, and tried again on the next run
            return f"{r['accession']}: {type(err).__name__} {str(err)[:140]}"

    with ThreadPoolExecutor(workers) as pool:
        for result in pool.map(one, todo):
            failed.append(result) if isinstance(result, str) else got.extend(result)
    if got:
        table = pa.concat_tables([old, pa.Table.from_pylist(got, SCHEMA)]).sort_by([("filed", "ascending"), ("accession", "ascending")])
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        pq.write_table(table, part, compression="zstd", compression_level=9)
        part.replace(path)
    return len(todo) - len(failed), failed
