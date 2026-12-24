"""The facts of a deal that only its prospectus states: the cutoff date, how many loans, and the balance.

The number of loans and the balance are used to check the loan files. The cutoff date is time zero.
"""
from __future__ import annotations

import collections
import datetime as dt
import re

from . import reports

MONTH = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE = rf"(?:{MONTH}) \d{{1,2}}, ?20\d\d"
CUT = r"cut-? ?off date"
AFTER = re.compile(rf"{CUT}([^.|]{{0,90}}?)({DATE})", re.I)
BEFORE = re.compile(rf"([^.|]{{0,40}}?)({DATE})[^.|a-z]{{0,6}}(?:[^.|]{{0,40}}?)(?<!prior to the )(?<!after the ){CUT}", re.I)
PERIOD = re.compile(r"through|until|extension|deferr|payment|distribution", re.I)      # a stretch of time, not the date itself
COUNT = re.compile(r"^\W*(?:Total |Aggregate |Initial )?Number of (?:Automobile |Auto |Initial |Motor Vehicle )?(?:Loan )?(?:Receivables|Contracts|Loans|Accounts)\b(?! (?:Originated|Outstanding|Serviced))", re.I)
BALANCE = re.compile(r"^\W*(?:Total |Initial )?(?:Aggregate |Cut-? ?off Date |Outstanding |Initial )*(?:Outstanding |Unpaid )?(?:Principal Balance|Pool Balance|Receivables Balance|Amount Financed)\b(?! (?:of|as a|per|range))", re.I)
ACROSS = 3                                   # a line with more numbers than this lists earlier deals or years


def cutoff(text: str, sold: dt.date) -> tuple[dt.date, str] | None:
    """The last day whose collections stay with the lender, and the words it was read from.

    Many dates sit near the words "cutoff date", because a prospectus lists earlier deals too. The one
    named most often in the four months before the sale is this deal's.
    """
    seen: collections.Counter = collections.Counter()
    words: dict[dt.date, str] = {}
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not re.search(CUT, line, re.I):
            continue
        if re.fullmatch(rf"\W*{CUT}\W*", line, re.I) and i + 1 < len(lines):               # a heading, with the date under it
            line = f"Cutoff date: {lines[i + 1][:160]}"
        for pattern in (AFTER, BEFORE):
            for hit in pattern.finditer(line):
                day = reports.dates(hit[2])
                if pattern is AFTER and PERIOD.search(hit[1]):
                    continue
                if day and 0 <= (sold - day[0]).days <= 150:
                    seen[day[0]] += 1
                    if day[0] not in words or "business" in hit[0] and "business" not in words[day[0]]:
                        words[day[0]] = hit[0][:240]
    if not seen:
        return None
    day = max(seen, key=lambda d: (seen[d], d))
    opens = day.day == 1 and not re.search(r"close of business", words[day], re.I) or re.search(r"opening of business", words[day], re.I)
    return (day - dt.timedelta(days=1) if opens else day), words[day]


def _numbers(line: str) -> list[float]:
    return [v for v in (reports.number(c) for c in line.split("|")[1:]) if v is not None]


def loans(text: str) -> int | None:
    """How many loans the pool holds. A line with several numbers splits the pool, and the largest is the
    whole of it."""
    for line in text.split("\n"):
        if COUNT.search(line):
            whole = [v for v in _numbers(line) if v == int(v) and v >= 1000]
            if 0 < len(whole) <= ACROSS:
                return int(max(whole))
    return None


def balance(text: str) -> float | None:
    """The pool's principal balance at the cutoff date, in dollars."""
    for line in text.split("\n"):
        if BALANCE.search(line):
            whole = [v for v in _numbers(line) if 5e7 <= v < 2e10]
            if 0 < len(whole) <= ACROSS:
                return max(whole)
    return None
