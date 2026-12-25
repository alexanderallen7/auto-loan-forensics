"""Which car loan deals exist, and every filing each one made, from the SEC's quarterly form index.

An index row names a form, a company, its CIK, a date and a file. A deal's filings are listed twice,
once for the trust and once for the company that set it up, so rows are kept for the trust alone.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass

import pyarrow as pa
import pyarrow.parquet as pq

from .. import config

LOAN_FORMS = ("ABS-EE", "ABS-EE/A")
ROW = re.compile(
    r"^(ABS-EE(?:/A)?|10-D(?:/A)?|424B\d|424H(?:/A)?) {2,}(\S.*?) {2,}(\d{1,10}) +(\d{4}-\d{2}-\d{2}) +"
    r"edgar/data/\d+/(\d{10}-\d{2}-\d{6})\.txt[ \r]*$", re.M)
TAG = re.compile(r"\b(20[12]\d)\s*-\s*([a-z]{0,3}\d{0,2})\b")
HEADING = re.compile(r"^Form Type +Company Name\b", re.M)


@dataclass(frozen=True)
class Lender:
    slug: str
    name: str
    kind: str            # carmaker, bank, retailer or independent: who owns the lender
    pattern: str


LENDERS = tuple(Lender(*row) for row in (
    ("santander-drive", "Santander Drive", "bank", r"^santander drive auto"),
    ("drive", "Drive", "bank", r"^drive auto"),
    ("exeter-select", "Exeter Select", "independent", r"^exeter select"),
    ("exeter", "Exeter", "independent", r"^exeter auto"),
    ("bridgecrest", "Bridgecrest", "retailer", r"^bridgecrest"),
    ("americredit", "AmeriCredit", "carmaker", r"^americredit auto"),
    ("carvana", "Carvana", "retailer", r"^carvana auto"),
    ("carmax-select", "CarMax Select", "retailer", r"^carmax select"),
    ("carmax", "CarMax", "retailer", r"^carmax auto"),
    ("gm-financial", "GM Financial", "carmaker", r"^gm financial consumer auto"),
    ("ford", "Ford Credit", "carmaker", r"^ford credit auto owner"),
    ("toyota", "Toyota", "carmaker", r"^toyota auto receivables"),
    ("honda", "Honda", "carmaker", r"^honda auto receivables"),
    ("hyundai", "Hyundai", "carmaker", r"^hyundai auto receivables"),
    ("nissan", "Nissan", "carmaker", r"^nissan auto receivables"),
    ("world-omni-select", "World Omni Select", "independent", r"^world omni select"),
    ("world-omni", "World Omni", "independent", r"^world omni auto receivables"),
    ("ally", "Ally", "bank", r"^ally auto receivables"),
    ("capital-one", "Capital One Prime", "bank", r"^capital one prime auto"),
    ("mercedes-benz", "Mercedes-Benz", "carmaker", r"^mercedes benz auto receivables"),
    ("volkswagen", "Volkswagen", "carmaker", r"^volkswagen auto loan"),
    ("bmw", "BMW", "carmaker", r"^bmw vehicle owner"),
    ("fifth-third", "Fifth Third", "bank", r"^fifth third auto"),
    ("usaa", "USAA", "bank", r"^usaa auto owner"),
    ("california-republic", "California Republic", "bank", r"^california republic auto"),
    ("porsche", "Porsche", "carmaker", r"^porsche .*auto"),
))
BY_SLUG = {x.slug: x for x in LENDERS}

# Checked before the lenders, in this order. Each trust left out is counted under one reason.
LEFT_OUT = (
    ("leases", r"\bleas(e|es|ed|ing)\b"),
    ("motorcycles", r"\bmotorcycles?\b|\bharley\b"),
    ("dealer inventory loans", r"\bfloor ?plan\b|\bdealer\b|\bwholesale\b"),
    ("pools that keep buying loans", r"\brevolving\b|\bmaster\b|\b20\d\d rev\d*\b|\bextended note\b"),
)
CAR_WORDS = re.compile(r"\bauto\b|automobile|\bvehicles?\b|\bcars?\b|\bmotors?\b|\btrucks?\b")


@dataclass(frozen=True)
class Trust:
    deal: str            # exeter-2022-1
    lender: str
    tag: str             # 2022-1
    year: int


def plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def trust_of(name: str) -> Trust | None:
    """The deal a company name stands for, or None. A name without a year and number is a company
    that sets up trusts and not a trust."""
    words = plain(name)
    if any(re.search(p, words) for _, p in LEFT_OUT):
        return None
    tag = TAG.search(name.lower())
    if not tag or not tag.group(2):
        return None
    for lender in LENDERS:
        if re.search(lender.pattern, words):
            label = f"{tag.group(1)}-{tag.group(2).upper()}"
            return Trust(f"{lender.slug}-{label.lower()}", lender.slug, label, int(tag.group(1)))
    return None


def reason_out(name: str) -> str:
    """Why a company that filed loan data is not one of the deals."""
    words = plain(name)
    for reason, pattern in LEFT_OUT:
        if re.search(pattern, words):
            return reason
    if not CAR_WORDS.search(words):
        return "other assets, mostly commercial mortgages"
    return "look at by hand" if TAG.search(name.lower()) else "companies that set up trusts"


def parse(text: str) -> pa.Table:
    """The index rows this project needs from one quarter's form.idx."""
    form, name, cik, filed, accession = [list(x) for x in zip(*ROW.findall(text))] or [[]] * 5
    return pa.table({
        "form": pa.array(form, pa.string()),
        "name": pa.array([n.strip() for n in name], pa.string()),
        "cik": pa.array([int(c) for c in cik], pa.int64()),
        "filed": pa.array([dt.date.fromisoformat(d) for d in filed], pa.date32()),
        "accession": pa.array(accession, pa.string()),
    })


def quarters(today: dt.date, first: tuple[int, int] = config.FIRST_INDEX) -> list[tuple[int, int]]:
    year, quarter = first
    out = []
    while (year, quarter) <= (today.year, (today.month + 2) // 3):
        out.append((year, quarter))
        year, quarter = (year, quarter + 1) if quarter < 4 else (year + 1, 1)
    return out


def index_path(year: int, quarter: int) -> str:
    return f"edgar/full-index/{year}/QTR{quarter}/form.idx"


def read(client, year: int, quarter: int) -> pa.Table:
    """One quarter's form.idx from the SEC, as the rows this project needs. The heading is what shows that it is the
    index: a new quarter's can have none of these rows yet, and so does a web page sent in its place."""
    path = index_path(year, quarter)
    text = client.get(path).content.decode("latin-1")
    if not HEADING.search(text[:2000]):                       # it begins at character 207 to 212 in every one since 2016
        start = " ".join(re.sub(r"<[^>]+>", " ", text[:2000]).split())[:80]
        raise RuntimeError(f'{path} came without its "Form Type / Company Name" heading, and starts "{start}"')
    return parse(text)


def zip_path(cik: int, accession: str) -> str:
    return f"edgar/data/{cik}/{accession.replace('-', '')}/{accession}.zip"


def text_path(cik: int, accession: str) -> str:
    return f"edgar/data/{cik}/{accession}.txt"


def sort_out(index: pa.Table) -> tuple[pa.Table, dict[int, Trust], Counter, list[str]]:
    """Split the index into the deals and the rest.

    Returns every filing of each deal, once; the deals by CIK; how many other trusts filed loan data,
    by the reason they are left out; and the names that need a look.
    """
    parties: dict[str, dict[int, str]] = {}                 # filing -> the companies it is listed under
    for form, name, cik, accession in zip(*(index[c].to_pylist() for c in ("form", "name", "cik", "accession"))):
        if form in LOAN_FORMS:
            parties.setdefault(accession, {})[cik] = name
    deals: dict[int, Trust] = {}
    left: dict[int, str] = {}
    look: set[str] = set()
    for listed in parties.values():
        found = {cik: t for cik, name in listed.items() if (t := trust_of(name))}
        for cik, t in found.items():
            if deals.setdefault(cik, t) != t:
                look.add(f"{listed[cik]} was {deals[cik].deal} in another filing")
        if not found:                                       # the trust's own name carries a year
            cik, name = max(listed.items(), key=lambda x: (bool(TAG.search(x[1].lower())), x[0]))
            left[cik] = reason_out(name)
            if left[cik] == "look at by hand":
                look.add(name)
    seen: set[str] = set()
    keep = []
    for i, (cik, accession) in enumerate(zip(index["cik"].to_pylist(), index["accession"].to_pylist())):
        if cik in deals and accession not in seen:
            seen.add(accession)
            keep.append(i)
    rows = index.take(pa.array(keep, pa.int64()))
    rows = rows.append_column("deal", pa.array([deals[c].deal for c in rows["cik"].to_pylist()], pa.string()))
    return rows, deals, Counter(left.values()), sorted(look)


INDEX_DIR = config.LAKE / "index"


def load(client, today: dt.date | None = None, workers: int = 4) -> pa.Table:
    """Every quarter's index rows. A quarter that has ended is read from the SEC once."""
    from concurrent.futures import ThreadPoolExecutor
    today = today or dt.date.today()
    INDEX_DIR.mkdir(parents=True, exist_ok=True)

    def one(q: tuple[int, int]) -> pa.Table:
        path = INDEX_DIR / f"{q[0]}q{q[1]}.parquet"
        ended = dt.date(q[0] + (q[1] == 4), q[1] * 3 % 12 + 1, 1) + dt.timedelta(days=5)
        if path.exists() and dt.date.fromtimestamp(path.stat().st_mtime) >= ended:
            return pq.read_table(path)
        table = read(client, *q)
        if table.num_rows == 0:
            raise RuntimeError(f"no rows in the index for {q}")
        pq.write_table(table, path)
        return table

    with ThreadPoolExecutor(workers) as pool:
        return pa.concat_tables(pool.map(one, quarters(today)))


def stored() -> pa.Table:
    """Every quarter's index rows that were read before, with nothing fetched."""
    return pa.concat_tables(pq.read_table(p) for p in sorted(INDEX_DIR.glob("*.parquet")))
