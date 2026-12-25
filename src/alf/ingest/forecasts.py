"""The share of each pool its lender assumed would be lost, read from the prospectus.

A lender that keeps the bottom slice of a deal has to publish the assumptions behind the value it puts on
that slice, and the loss assumption is one of them. Lenders that keep a slice of every class instead do
not publish one. The sentence and the link behind every number are stored beside it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pyarrow as pa
import pyarrow.parquet as pq

from .. import config
from . import documents, prospectus

OUT = config.LAKE / "forecasts.parquet"
PCT = r"(\d{1,3}(?:\.\d+)?) ?%"
ABOUT = r"(?:approximately |about )?"
NEAR = 45                                    # lines after the sentence that can hold its timing table

# How lenders word it. The first group is always the assumption itself, and a second one, where there is
# one, is the loss through the date the deal is expected to be called.
WORDINGS = [
    ("life and to call", rf"net losses on the receivables from the cut-? ?off date through maturity of the receivables,? as a percentage of the initial pool balance,? equals? {ABOUT}{PCT},? and from the cut-? ?off date through the optional (?:redemption|purchase)[^%]*? equals? {ABOUT}{PCT}"),
    ("to call", rf"net losses on the receivables from the cut-? ?off date through the optional purchase[^%]*? equals? {ABOUT}{PCT}"),
    ("life", rf"lifetime cumulative net loss(?:es)? rate (?:of|equal to) {ABOUT}{PCT}"),
    ("life", rf"assumed (?:lifetime )?cumulative net loss rate as a percentage of the Pool Balance as of the Cut-? ?off Date of {ABOUT}{PCT}"),
    ("life", rf"projected net loss rate as a percentage of the aggregate[^%]*? of {ABOUT}{PCT}"),
    ("life", rf"cumulative net losses on the receivables,? as a percentage of the initial (?:net )?pool balance,? will be {ABOUT}{PCT}"),
    ("life", rf"as a percentage of total cumulative net losses of {ABOUT}{PCT}"),
    ("life", rf"cumulative net losses on the receivables are assumed to be {ABOUT}{PCT} of the Cut-? ?off Date Pool Balance"),
    ("table only", r"cumulative net losses on the receivables,? as a percentage of the initial (?:net )?pool balance,? (?:occur each month at the following rates|will be at the levels set forth in the chart below)"),
]
WORDINGS = [(kind, re.compile(p, re.I)) for kind, p in WORDINGS]
YEARS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}
COUNT = {"two": 2, "three": 3, "four": 4}
PAGE_BREAK = re.compile(r"\s*(?:[A-Z]?-?\d{1,3}|Table of Contents)?\s*", re.I)


@dataclass
class Forecast:
    basis: str                               # what the lender's number covers: "life", "to call" or "table only"
    life: float                              # share of the pool lost, start to finish
    to_call: float | None                    # share lost by the date the deal is expected to be called
    timing: str                              # "monthly table", "ranges of months", "years", "years of defaults" or "none"
    curve: list[float]                       # share of the pool lost by the end of month 1, 2, 3...
    sentence: str
    line: int
    terms: dict[str, float | str] = field(default_factory=dict)


def _share(text: str) -> float:
    return round(float(text) / 100, 6)


def _monthly(lines: list[str]) -> list[float]:
    """A printed table of months and percentages, two to eight columns across."""
    got: dict[int, float] = {}
    started = False
    for line in lines:
        cells = [c.strip() for c in line.split("|")]
        pairs = []
        if len(cells) >= 2 and len(cells) % 2 == 0:
            pairs = [(cells[i], cells[i + 1]) for i in range(0, len(cells), 2)]
        good = [(int(m), _share(p.rstrip("% "))) for m, p in pairs
                if re.fullmatch(r"\d{1,2}", m) and re.fullmatch(r"\d{1,3}(?:\.\d+)? ?%?", p)]
        if good and len(good) == len(pairs):
            started = True
            got.update(good)
        elif started and not cells[0].lower().startswith("month"):      # the heading is printed again on a new page
            break
    if not got:
        return []
    months = sorted(got)
    if months != list(range(1, months[-1] + 1)):
        raise ValueError(f"the monthly table skips from {months[0]} to {months[-1]}: {months}")
    return [got[m] for m in months]


def _ranges(lines: list[str]) -> list[float]:
    """'Months 1 - 12: | 25%' and so on: each range's share is spread evenly over its months."""
    out: list[float] = []
    for line in lines:
        hit = re.match(rf"^\W*(?:Collection Periods?|Months?|Periods?)?[\s|]*(\d+)\s*(?:\W+|to|through)\s*(\d+)?\s*(\+|and (?:after|thereafter|later))?\W*(?:\|\s*)?{ABOUT}{PCT}\s*$", line.strip(), re.I)
        if not hit:
            if out:
                break
            continue
        start, end, share = int(hit[1]), int(hit[2]) if hit[2] else None, _share(hit[4])
        if start != len(out) + 1:
            raise ValueError(f"the ranges do not follow on: {line}")
        months = (end - start + 1) if end else 12
        if share or end:
            out += [share / months] * months
    return out


def _years(text: str) -> list[float]:
    """'25% of defaults occur in the first year after the closing date, 35% ... in the second year'."""
    shares: dict[int, float] = {}
    for p, each, years in re.findall(rf"{PCT} of (?:the )?(?:losses|defaults)(?: will)? occur in (each of the first (\w+) years|the \w+ year)", text, re.I):
        if years:
            shares.update({y: _share(p) for y in range(1, COUNT[years.lower()] + 1)})
        else:
            shares[YEARS[each.split()[1].lower()]] = _share(p)
    if not shares:
        return []
    if sorted(shares) != list(range(1, len(shares) + 1)):
        raise ValueError(f"years missing: {sorted(shares)}")
    return [shares[y] / 12 for y in sorted(shares) for _ in range(12)]


DEFAULTS = re.compile(rf"{PCT} of (?:the )?defaults(?: will)? occur", re.I)
LAG = re.compile(r"lag time between default and recovery of (\w+) months", re.I)


def _net_of_recoveries(defaults: list[float], back: float, lag: int) -> list[float]:
    """Running defaults, as shares of all of them, turned into running net losses as shares of the final net loss.
    `back` is recovered on each one, `lag` months later. The last recoveries come after the last defaults, so
    the net loss is at its highest just before they do."""
    by = lambda month: 0.0 if month <= 0 else defaults[min(month, len(defaults)) - 1]
    return [(by(m) - back * by(m - lag)) / (1 - back) for m in range(1, len(defaults) + lag + 1)]


def _running(parts: list[float]) -> list[float]:
    out, total = [], 0.0
    for p in parts:
        total += p
        out.append(total)
    return out


def _terms(text: str) -> dict[str, float | str]:
    """The other assumptions printed with it. They are kept for the methods page and are not used to score."""
    out: dict[str, float | str] = {}
    for name, pattern in [
        ("discount_rate", rf"discounted at (?:a rate of )?{ABOUT}{PCT}"),
        ("discount_rate", rf"discount rate applied to the cash flows [^%]{{0,160}}? of {PCT}"),
        ("abs_speed", rf"(?:at|of) (?:a |an )?(?:rate (?:equal to the |of ))?{PCT} (?:ABS|Prepayment Assumption)"),
        ("crr_speed", rf"at an? {PCT} CRR"),
        ("severity", rf"loss severity (?:rate |for each defaulted receivable )?of {PCT}"),
        ("severity", rf"have an? {PCT} severity"),
        ("recovery_rate", rf"recovery (?:rate )?(?:on [^%]{{0,80}}? )?(?:of|is) {PCT}"),
    ]:
        hit = re.search(pattern, text, re.I)
        if hit and name not in out:
            out[name] = _share(hit[1])
    return out


def find(text: str) -> Forecast | None:
    """The lender's loss assumption, or None when the prospectus does not give one."""
    lines = [x for x in text.split("\n") if not PAGE_BREAK.fullmatch(x)]
    for kind, pattern in WORDINGS:
        for i, line in enumerate(lines):
            hit = pattern.search(line)
            if hit:
                return _read(kind, hit, lines, i)
    return None


def _read(kind: str, hit: re.Match, lines: list[str], i: int) -> Forecast:
    after = lines[i + 1:i + NEAR]
    monthly = _monthly(after)
    timing, curve = "none", []
    life = _share(hit[1]) if hit.groups() else None
    to_call = _share(hit[2]) if kind == "life and to call" else life if kind == "to call" else None
    if monthly:
        timing = "monthly table"
        if monthly[-1] > 0.9 and life is not None and life < 0.6:          # a share of the total, not of the pool
            curve = [round(s * life, 8) for s in monthly]
        elif any(b < a for a, b in zip(monthly, monthly[1:])):
            # Ford 2024-A's column is headed "Cumulative Net Loss" and holds each month's loss instead
            curve = monthly = [round(x, 8) for x in _running(monthly)]
            timing = "monthly table of single months"
        else:
            curve = monthly
        if kind == "table only":
            life = monthly[-1]
    else:
        parts, timing = _ranges(after), "ranges of months"
        if not parts:
            # only sentences about these losses: the paragraph itself and the one after it
            words = " ".join([lines[i][hit.start():], *lines[i + 1:i + 3]])
            parts, timing = _years(words), "years"
        if parts:
            if abs(sum(parts) - 1) > 0.011:
                raise ValueError(f"the timing adds up to {sum(parts):.4f}")
            shares = _running(parts)
            near = " ".join(lines[i:i + 5])
            back, lag = _terms(near).get("recovery_rate"), LAG.search(near)
            if timing == "years" and DEFAULTS.search(words) and back and lag:          # CarMax says when loans default, and when the money comes back
                shares, timing = _net_of_recoveries(shares, back, COUNT[lag[1].lower()]), "years of defaults"
            curve = [round(s * life, 8) for s in shares]
        else:
            timing = "none"
    if curve and timing != "years of defaults" and any(b < a - 1e-9 for a, b in zip(curve, curve[1:])):
        raise ValueError("the loss curve goes down")
    context = "\n".join(lines[max(0, i - 25):i + NEAR])
    return Forecast(kind, life, to_call, timing, curve, _sentence(lines[i], hit), i, _terms(context))


def _sentence(line: str, hit: re.Match) -> str:
    """The words around the number, from the start of its bullet, at most 600 characters."""
    text = re.sub(r"^[\W_]+(?=\w)", "", line)
    start = max(0, text.find(hit[0]) - 160)
    if start:
        start = text.find(" ", start) + 1
    return text[start:start + 600].strip()


SCHEMA = pa.schema([
    ("deal", pa.string()), ("lender", pa.string()), ("accession", pa.string()), ("form", pa.string()), ("filed", pa.date32()),
    ("link", pa.string()), ("keeps", pa.string()), ("published", pa.bool_()), ("basis", pa.string()), ("life", pa.float64()),
    ("to_call", pa.float64()), ("timing", pa.string()), ("curve", pa.list_(pa.float64())), ("sentence", pa.string()),
    ("discount_rate", pa.float64()), ("abs_speed", pa.float64()), ("crr_speed", pa.float64()), ("severity", pa.float64()),
    ("recovery_rate", pa.float64()),
    ("cutoff", pa.date32()), ("cutoff_words", pa.string()), ("loans_stated", pa.int64()), ("balance_stated", pa.float64())])


def keeps(text: str) -> str:
    """Which slice the lender says it will hold to meet the risk retention rules."""
    bottom = bool(re.search(r"eligible\s+horizontal\s+residual\s+interest", text, re.I))
    every = bool(re.search(r"eligible\s+vertical\s+interest|5% (?:\([^)]*\) )?of (?:the )?(?:initial [^.]{0,60}of )?each (?:class|of the class)", text, re.I))
    return "both" if bottom and every else "bottom slice" if bottom else "slice of every class" if every else "not stated"


def link(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"


def row(deal: str, lender: str, docs: list[dict]) -> dict:
    """One deal's line in the forecasts table, from the documents of its final prospectus. The cutoff date,
    the number of loans and the balance stated there come along, because they are read from the same pages."""
    main = max(docs, key=lambda d: len(d["text"]))
    got = find(main["text"])
    cut = prospectus.cutoff(main["text"], main["filed"])
    base = {"deal": deal, "lender": lender, "accession": main["accession"], "form": main["form"], "filed": main["filed"],
            "link": link(main["cik"], main["accession"]), "keeps": keeps(main["text"]), "published": got is not None,
            "cutoff": cut and cut[0], "cutoff_words": cut and cut[1], "loans_stated": prospectus.loans(main["text"]),
            "balance_stated": prospectus.balance(main["text"])}
    if got:
        base |= {"basis": got.basis, "life": got.life, "to_call": got.to_call, "timing": got.timing, "curve": got.curve,
                 "sentence": got.sentence, **got.terms}
    return {n: base.get(n) for n in SCHEMA.names}


def read_one(deal: str) -> dict:
    table = pq.read_table(documents.PROSPECTUSES / f"{deal}.parquet")
    return row(deal, deal.rsplit("-20", 1)[0], table.to_pylist())


def save(rows: list[dict]) -> pa.Table:
    table = pa.Table.from_pylist(sorted(rows, key=lambda r: r["deal"]), SCHEMA)
    pq.write_table(table, OUT.with_suffix(".part"), compression="zstd")
    OUT.with_suffix(".part").replace(OUT)
    return table
