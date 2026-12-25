"""Each deal's bond classes, from the deal's first monthly report: the original balances, the interest rates,
and the cash held in reserve behind them.

In the first month a class still owes what it was sold for, so its starting balance is the original one. The
lenders lay their reports out differently, and the balances are looked for in the ways listed in READINGS. A
deal counts only if

  - the classes run in order with none missing (A-1, A-2, A-3 ... B, C),
  - their sum is printed in the same report, to the dollar, or every class's pool factor is its ending
    balance over its original one,
  - they come to no more than the loans behind them, and
  - every rate, on its balance and for some number of days, gives an amount of interest that the report
    prints, give or take the rounding of what is printed.

A floating-rate class then takes the rate of the fixed class sold beside it.

The reserve account's balance is the amount its lines agree on, if that is 0.05% to 5% of the pool.

Two kinds of cash reach the bonds without coming from the loans. Honda's deals hold one more account: most of
their loans carry a rate below what the bonds pay, and cash set aside at the sale makes up the difference every
month. (Other lenders sell fewer bonds against such loans.) And Exeter's affiliate put cash of its own into six
deals sold in 2022, and gave up a servicing fee or two, which only the notes under their reports say.

What the classes together are still owed is read from every later report too, to hold the deal model against.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .. import config
from . import documents as D
from .deal_months import DEAL_MONTHS

OUT = config.LAKE / "bonds.parquet"
PAID_IN = config.LAKE / "paid_in.parquet"
OWED = config.LAKE / "owed.parquet"
CLASS = r"(A\s*-?\s*\d(?:\s*-?\s*[ab])?|[A-F])"
LABEL = re.compile(rf"^(?:[\[{{(]?\d{{1,3}}[\]}})]?\.?\s*\|?\s*){{0,2}}(?:[a-z]\.\s*)?(original\s+)?(?:(class)\s*)?{CLASS}(?![\w-])(?!\s*(?:,|and\b|&))(.*)$", re.I)
AMOUNT = re.compile(r"^\$?\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{7,}(?:\.\d+)?)$")
PERCENT = re.compile(r"(\d{1,2}\.\d{2,8})\s*%")
PLAIN_RATE = re.compile(r"^\d{1,2}\.\d{6,8}$")          # Ally prints 2.30000000 under "Note Rate"
NAMED = re.compile(rf"class\s+{CLASS}\s+(\d{{1,2}}(?:\.\d{{1,5}})?)\s*%\s+asset", re.I)
FLOATING = re.compile(rf"class\s+{CLASS}\b[^|\n]{{0,40}}?\b(?:floating|libor|sofr)", re.I)
MONTHLY = re.compile(rf"^(?:[a-z]\.\s*)?class\s+{CLASS}\s+(?:monthly interest|interest distribution)\s*\|\s*([\d,]+\.\d\d)$", re.I)
ORIGINAL = re.compile(rf"original\s+class\s+{CLASS}\s+note balance\s*(?:\(\d+\))?\s*([\d,]+\.\d\d)", re.I)
WITH_RATE = re.compile(rf"class\s+{CLASS}\s+[\d,]+\.\d\d\s+[\d,.]+\s+(\d{{1,2}}\.\d+)\s*%\s+\d", re.I)
NOTHING_PAID = re.compile(rf"^total paid to\s+{CLASS}\s+holders\s*\|\s*0\.00$", re.I)
KEPT = re.compile(rf"^interest\s*-\s*class\s+{CLASS}\s+notes(?:\s*\|\s*\$?0\.00)+$", re.I)
SMALLEST = 1_000_000                                   # no class is smaller
LONG_LINE = 400
RESERVE = re.compile(r"\breserve (?:account|acct|fund|amount|balance)|\bcash reserve", re.I)
IN_RESERVE = re.compile(r"(?:beginning of period|ending) reserve account balance\s*\(\d+\)\s*([\d,]+\.\d\d)", re.I)
ACCOUNT = {k: re.compile(words + r"\s*\|\s*\$?([\d,]+\.\d\d)", re.I) for k, words in (
    ("begins", "beginning yield supplement account balance"), ("ends", "ending yield supplement account balance"), ("put in", "yield supplement deposit"),
    ("given back", "release of yield supplement account balance to seller"))}
GIVEN = re.compile(r"capital contribution of \$([\d,]+(?:\.\d\d)?) was made by [^|\n]{3,80}? to [^|\n]{3,120}? on ([A-Z][a-z]+ \d{1,2}, \d{4})")
FEE_GIVEN_UP = re.compile(r"servicing fee has been reduced by the amount of a capital contribution", re.I)
RESERVE_ROWS = 9                                       # Hyundai names the account in a heading and not in the rows under it


def name(label: str) -> str:
    """"A - 2 - B" and "a-2b" are both A-2b."""
    s = re.sub(r"[\s-]", "", label).upper()
    return s if len(s) == 1 else f"A-{s[1]}{s[2:].lower()}"


def order(cls: str) -> tuple:
    return (cls[0], cls[2:])


def amounts(cells: list[str]) -> list[float]:
    got = [AMOUNT.match(c.strip()) for c in cells]
    return [float(m.group(1).replace(",", "")) for m in got if m]


def cells_of(line: str) -> list[str]:
    return [c.strip() for c in line.split("|")]


# ------------------------------------------------------------------------------ where the balances are
def across(rows: list[str]) -> dict[str, float]:
    """A heading of classes, then a line called Original Note Balance (Santander, Exeter, Bridgecrest)."""
    heading = None
    for line in rows:
        cells = cells_of(line)
        named = [re.fullmatch(rf"class\s+{CLASS}", c, re.I) for c in cells]
        if len(cells) > 2 and all(named[:-1]) and cells[-1].lower() == "total":
            heading = [name(m.group(1)) for m in named[:-1]]
        elif heading and re.search(r"original note balance", line, re.I):
            got = amounts(cells)
            if len(got) == len(heading) + 1 and round(sum(got[:-1])) == round(got[-1]):
                return dict(zip(heading, got))
    return {}


def stacked(rows: list[str]) -> dict[str, float]:
    """A line with the class alone, then its original balance under it (World Omni)."""
    out, cls = {}, None
    for line in rows:
        if m := re.fullmatch(rf"class\s+{CLASS}", line.strip(), re.I):
            cls = name(m.group(1))
        elif cls and re.match(r"original note balance\s*\|", line.strip(), re.I) and (got := amounts(cells_of(line))):
            out.setdefault(cls, got[0])
            cls = None
    return out


def labeled(rows: list[str]):
    """Each row that starts with a class: the class, whether it says original, and the rest."""
    for line in rows:
        m = LABEL.match(line.strip())
        # A lone letter has to have the word class in front of it or a cell to itself.
        if m and (m.group(2) or len(name(m.group(3))) > 1 or m.group(4).strip().startswith("|")):
            yield name(m.group(3)), bool(m.group(1)), cells_of(m.group(4))


def said(rows: list[str]) -> dict[str, float]:
    """Rows that say so: "Original Class A-1 Note Balance" (Carvana)."""
    out = {}
    for cls, original, cells in labeled(rows):
        if original and (got := amounts(cells)):
            out.setdefault(cls, got[0])
    return out


def in_rows(rows: list[str]) -> dict[str, float]:
    """The first large amount on the first row for each class: the balance the month began with."""
    out = {}
    for cls, _, cells in labeled(rows):
        if cls not in out and (got := [a for a in amounts(cells) if a >= SMALLEST]):
            out[cls] = got[0]
    return out


def in_text(rows: list[str]) -> dict[str, float]:
    """The same words as `said`, in a page whose text comes as one long line (Carvana from 2023 on)."""
    out = {}
    for m in ORIGINAL.finditer(" ".join(rows)):
        out.setdefault(name(m.group(1)), float(m.group(2).replace(",", "")))
    return out


READINGS = (across, stacked, said, in_text, in_rows)


# --------------------------------------------------------------------------------------------- the rates
def rates(rows: list[str], balance: dict[str, float]) -> tuple[dict[str, float], set[str]]:
    """The rate of each class: of the percentages printed beside it, the first one its interest fits."""
    text = "\n".join(rows)
    out = {}
    for cls, tries in _beside(rows, text).items():
        fits = [r for r in tries if r > 0 and cls in balance and not unearned(text, {cls: balance[cls]}, {cls: r})]
        out[cls] = fits[0] if fits else 0.0 if 0.0 in tries else tries[0]
    return out, {name(m.group(1)) for m in FLOATING.finditer(text)}


def _beside(rows: list[str], text: str) -> dict[str, list[float]]:
    """Every percentage under 20 printed for a class, in its own rows, under it, or in the heading."""
    out, cls = {}, None
    add = lambda cls, rate: out.setdefault(cls, []).append(rate)
    for line in rows:
        if m := re.fullmatch(rf"class\s+{CLASS}", line.strip(), re.I):
            cls = name(m.group(1))
        elif cls and (m := re.match(r"coupon\s*\|\s*(\d{1,2}\.\d+)\s*%", line.strip(), re.I)):
            add(cls, float(m.group(1)) / 100)
    note_rate = re.search(r"\bnote rate\b", text, re.I)
    for cls, original, cells in labeled(rows):
        if original or "factor" in " ".join(cells).lower():
            continue
        days = {round(int(c) / 360, 4) for c in cells if re.fullmatch(r"\d{1,2}", c)}
        found = [float(p) / 100 for c in cells for p in PERCENT.findall(c)]
        if not found and note_rate and len(amounts(cells)) > 1:
            found = [float(c) / 100 for c in cells if PLAIN_RATE.match(c)]
        for rate in reversed(found):
            if rate < 0.2 and round(rate, 4) not in days:
                add(cls, rate)
    for m in WITH_RATE.finditer(" ".join(rows)):
        add(name(m.group(1)), float(m.group(2)) / 100)
    for m in NAMED.finditer(text):
        add(name(m.group(1)), float(m.group(2)) / 100)
    # Classes the lender kept can carry no interest. They are paid nothing in a month when the others are.
    for line in rows:
        if (m := NOTHING_PAID.match(line.strip())) and name(m.group(1))[0] != "A" or (m := KEPT.match(line.strip())):
            add(name(m.group(1)), 0.0)
    return out


def from_interest(rows: list[str], balance: dict[str, float], days: int, first: list[str], original: dict[str, float]) -> dict[str, float]:
    """CarMax prints interest and no rates. In the second month every class earns a full month, so a fixed
    rate is twelve times the interest over the balance. A-1 is paid by the day, and the number of days is
    the one nearest a calendar month whose rate also gives the first month's interest."""
    out = {}
    for line in rows:
        if (m := MONTHLY.match(line.strip())) and (cls := name(m.group(1))) in balance and cls not in out:
            interest = float(m.group(2).replace(",", ""))
            if not interest:                               # a class the lender kept can carry no interest
                if cls[0] != "A":
                    out[cls] = 0.0
                continue
            if cls != "A-1":
                out[cls] = round(12 * interest / balance[cls], 6)
                continue
            tries = [round(interest * 360 / n / balance[cls], 7) for n in sorted(range(26, 37), key=lambda n: abs(n - days))]
            fits = [r for r in tries if not unearned("\n".join(first), {cls: original[cls]}, {cls: r})]
            out[cls] = (fits or tries)[0]
    return out


def fill(rate: dict[str, float], floating: set[str], classes: list[str]) -> dict[str, float]:
    """A floating class takes the rate of the fixed one with the same number, or failing that the next class's."""
    out = dict(rate)
    for cls in classes:
        if cls in floating or (cls.endswith("b") and cls[:-1] + "a" in rate):
            steady = [c for c in classes if c != cls and c[0] == cls[0] and c in rate and c not in floating and not c.endswith("b")]
            twin = [c for c in steady if c[:3] == cls[:3]]
            if twin or steady:
                out[cls] = rate[(twin or steady)[0]]
    return out


# ---------------------------------------------------------------------------------------------- the tests
def printed(text: str) -> set[int]:
    """Every whole-dollar amount in the text, to look a total up in."""
    return {round(float(a.replace(",", ""))) for a in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text)}


def unearned(text: str, balance: dict[str, float], rate: dict[str, float]) -> list[str]:
    """Classes whose rate gives no amount of interest printed in the report, for 1 to 75 days. A-1's rate has
    more decimals than some reports print, which is what the allowance is for."""
    known = np.unique([float(a.replace(",", "")) for a in re.findall(r"(?<![\d.,])\d[\d,]*(?:\.\d\d)?(?![\d.,]*\d)", text)])
    days = np.arange(1, 76) / 360
    out = []
    for cls in balance:
        if rate.get(cls, 0) <= 0:
            continue
        interest = balance[cls] * rate[cls] * days
        decimals = len(f"{rate[cls] * 100:.6f}".rstrip("0").split(".")[1])
        allowed = 1.01 + (balance[cls] * 0.5 / 10 ** (max(decimals, 2) + 2) * days if cls == "A-1" else 0)
        i = np.clip(np.searchsorted(known, interest), 1, len(known) - 1)
        if not (np.minimum(np.abs(known[i] - interest), np.abs(known[i - 1] - interest)) <= allowed).any():
            out.append(cls)
    return out


def factors_agree(rows: list[str], balance: dict[str, float]) -> bool:
    """Every class has a row whose pool factor is its ending balance over its original one, to the decimals
    the factor is printed with."""
    good = set()
    near = lambda share, factor: abs(share - float(factor)) < max(2e-6, 0.5 / 10 ** len(factor[2:]) + 1e-9)
    for cls, _, cells in labeled(rows):
        got = amounts(cells)
        ends = [c for c in cells if re.fullmatch(r"[01]\.(?:\d\d|\d{5,8})", c)]
        if cls in balance and balance[cls] in got and any(near(g / balance[cls], f) for g in got for f in ends):
            good.add(cls)
    return good == set(balance)


def complete(classes: list[str]) -> bool:
    """A-1, A-2 (or its two halves), A-3 ... or one A, then B, C ... with none missing."""
    numbers = sorted({int(c[2]) for c in classes if len(c) > 1})
    letters = sorted({c[0] for c in classes})
    return (bool(numbers) or "A" in classes) and numbers == list(range(1, len(numbers) + 1)) and letters == [chr(65 + i) for i in range(len(letters))]


def balances(rows: list[str], pool: float) -> tuple[dict[str, float], str]:
    """The first reading that passes every test, or nothing and the last reason."""
    known, why = printed("\n".join(rows)), "no classes found"
    for reading in READINGS:
        got = reading(rows)
        if any(len(c) > 1 for c in got):                   # beside A-1 and A-2, "Class A" is their total
            got.pop("A", None)
        if not got:
            continue
        total = sum(got.values())
        if not complete(list(got)):
            why = f"classes found: {', '.join(sorted(got, key=order))}"
        elif round(total) not in known and not factors_agree(rows, got):
            why = f"the sum {total:,.0f} is not printed"
        elif not 0.5 * pool < total <= 1.02 * pool:
            why = f"{total / pool:.0%} of the pool"
        else:
            return got, ""
    return {}, why


# ------------------------------------------------------------------------------------ the reserve account
def reserve(rows: list[str], pool: float) -> float | None:
    """The cash in the reserve account after the first payment. Reports print it as the required, starting and
    ending balance, so the amount printed most often is it. An amount printed once has to be called required."""
    seen, called, inside = {}, set(), 0

    def add(amount: str, words: str) -> None:
        value = float(amount.replace(",", ""))
        if 0.0005 * pool <= value <= 0.05 * pool:
            seen[value] = seen.get(value, 0) + 1
            if re.search(r"specified|required|initial|original", words, re.I):
                called.add(value)

    for line in rows:
        if len(line) > LONG_LINE:                          # a page whose text comes as one line (Carvana from 2023 on)
            for m in IN_RESERVE.finditer(line):
                add(m.group(1), "")
            continue
        inside = RESERVE_ROWS if re.fullmatch(r"[IVX]+\.\s*(?:\|\s*)?reserve account", line.strip(), re.I) else inside - 1
        if (inside > 0 or RESERVE.search(line)) and not re.search(r"class n reserve", line, re.I):
            for amount in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", line):
                add(amount, line)
    best = max(seen, key=lambda v: (seen[v], v in called), default=None)
    return best if best is not None and (seen[best] > 1 or best in called) else None


# --------------------------------------------------------------------------------- the supplement account
def supplement(reports: list[str]) -> list[float]:
    """What the account paid toward each month's bonds, less what went back to the lender at the end. A month's
    report is the one that begins with the balance the month before ended with, whatever date it carries."""
    months = {}
    for text in reports:
        got = {k: rx.search(text) for k, rx in ACCOUNT.items()}
        if all(got.values()):
            line = {k: float(m.group(1).replace(",", "")) for k, m in got.items()}
            months[line["begins"]] = line
    out, balance = [], max(months, default=None)
    while line := months.pop(balance, None):
        out.append(round(line["put in"] - line["given back"], 2))
        balance = line["ends"]
    return out


# -------------------------------------------------------------------------------- cash from the lender itself
def contributions(t: pd.DataFrame) -> list[dict]:
    """What the lender or its affiliate put into the trust, from the notes under its reports: each payment once, in
    the first month whose report shows it. A fee that was given up comes without an amount, because the reports go on
    printing the first month's."""
    out, seen = [], set()
    for (period, accession), part in sorted(t.groupby(["period", "accession"]), key=lambda g: (g[0][0], g[1].filed.iloc[0])):
        text, n = "\n".join(part.text), period.year * 12 + period.month - 1
        found = [("fee", None, None)] if FEE_GIVEN_UP.search(text) else []
        found += [("cash", float(m.group(1).replace(",", "")), dt.datetime.strptime(m.group(2), "%B %d, %Y").date()) for m in GIVEN.finditer(text)]
        for what, amount, day in found:
            key = (what, amount, day or n)
            if key not in seen:
                seen.add(key)
                out.append({"period": n, "what": what, "amount": amount, "paid_on": day, "accession": accession})
    return out


# ----------------------------------------------------------------------------- what is owed in a later month
WHOLE = (re.compile(r"end of period notes? balance", re.I), re.compile(r"note balance \(sum", re.I))          # lines that end with every class together
TOGETHER = re.compile(r"aggregate note balance after all distributions\s*(?:\{[^}]*\})?[\s|]*\(\d+\)[\s|]*\$?([\d,]+\.\d\d)", re.I)
ON_DAY = re.compile(r"^note balance @ (\d\d)/(\d\d)/(\d\d)\s*\|", re.I)
AFTER = re.compile(rf"class\s+{CLASS}\s+note balance after class\s+\S+\s+monthly principal payment[\s|]*\(\d+\)[\s|]*\$?([\d,]+\.\d\d)", re.I)
ANY_AMOUNT = re.compile(r"^\$?\s*\(?(\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d+\.\d\d|0)\)?$")
NOTHING = re.compile(r"^\$?\s*[-\u2013\u2014]$")


def still_owed(rows: list[str], sold: dict[str, float]) -> float | None:
    """What all the classes together are owed after a month's payment, or None if the report can't be read. A deal
    pays from the top class down, so the one being paid can owe any part of what it was sold for, and every class
    below it has to owe all of it. When nothing is left out of the paying class either, the report has to say that
    the ones above it are gone."""
    total, best = sum(sold.values()), [float(m.group(1).replace(",", "")) for m in TOGETHER.finditer(" ".join(rows))]
    number = lambda c: 0.0 if NOTHING.match(c) else float(m.group(1).replace(",", "")) if (m := ANY_AMOUNT.match(c)) else None
    days = {}
    for line in rows:
        cells = cells_of(re.sub(r"^\(\d+\)\s*\|\s*", "", line.strip()))
        got = [x for c in cells[1:] if (x := number(c)) is not None]
        if got and any(rx.search(line) for rx in WHOLE):
            best.append(got[-1])
        if got and (m := ON_DAY.match(line.strip())):
            days.setdefault((m.group(3), m.group(1), m.group(2)), []).append(got[-1])
    if days:
        best.append(max(days[max(days)]))
    if best:
        return max(best) if 0 <= max(best) <= total + 1 else None
    found = {name(m.group(1)): float(m.group(2).replace(",", "")) for m in AFTER.finditer(" ".join(rows))}
    for cls, original, cells in labeled(rows):
        if cls not in sold or cls in found or original:
            continue
        got = [x for c in cells if c and (x := number(c)) is not None]
        shares = [c for c in cells if re.fullmatch(r"[01]\.\d{5,8}", c)]
        by_factor = [x for x in got if any(abs(x / sold[cls] - float(f)) <= 0.51 / 10 ** len(f[2:]) for f in shares[-1:])]
        about = [float(c[:-1]) / 100 for c in cells if re.fullmatch(r"[\d.]+%", c)]
        less = [z for i, (x, y) in enumerate(zip(got, got[1:])) for z in dict.fromkeys(got[i + 2:i + 3] + got[-1:])          # began with, paid, left
                if 0.01 * sold[cls] < x <= sold[cls] + 1 and abs(x - y - z) < 0.011 and all(abs(z / sold[cls] - a) < 0.0006 for a in about)]
        if by_factor or less:
            found[cls] = (by_factor or less)[-1]
    steps: dict[str, list[str]] = {}                       # A-2a and A-2b are paid side by side
    for cls in sorted(sold, key=order):
        steps.setdefault(cls[:3], []).append(cls)
    steps = list(steps.values())
    paying = next((i for i, step in enumerate(steps) if any(found.get(c, 0.0) > 0 for c in step)), None)
    if paying is None or any(c not in found for c in steps[paying]) or any(abs(found.get(c, -1.0) - sold[c]) > 1 for step in steps[paying + 1:] for c in step):
        return None
    untouched = all(abs(found[c] - sold[c]) <= 1 for c in steps[paying])
    if untouched and any(c not in found for step in steps[:paying] for c in step):
        return None
    return sum(found[c] for step in steps[paying:] for c in step)


def owed_by_month(t: pd.DataFrame, sold: dict[str, float], first: int) -> dict[int, float]:
    """Every month's balance of all the classes together, from the last filing for the month that can be read."""
    out = {}
    for period, part in t.groupby("period"):
        for _, report in sorted(part.groupby("accession"), key=lambda g: g[1].filed.iloc[0], reverse=True):
            owed = still_owed("\n".join(report.text).split("\n"), sold)
            if owed is not None:
                out[period.year * 12 + period.month - 1 - first + 1] = owed
                break
    return dict(sorted(out.items()))


# ------------------------------------------------------------------------------------------------ a deal
def dated(t: pd.DataFrame) -> pd.Series:
    """The month each report covers. One that doesn't say covers the month before it was filed."""
    return pd.Series([p if pd.notna(p) else f.replace(day=1) - dt.timedelta(days=1) for p, f in zip(t.period, t.filed)], index=t.index, dtype=object)


def early_reports(deal: str) -> list[pd.DataFrame]:
    """The first month's reports, the newest filing first, and then the second month's."""
    t = pq.read_table(D.REPORTS / f"{deal}.parquet").to_pandas()
    t["period"] = dated(t)
    out = []
    for period in sorted(t.period.unique())[:2]:
        part = t[t.period == period]
        out.append([g for _, g in sorted(part.groupby("accession"), key=lambda g: str(g[1].filed.iloc[0]), reverse=True)])
    return out


def one(deal: str, pool: float) -> tuple[list[dict], str]:
    """The deal's classes and "", or nothing and the reason."""
    months = early_reports(deal)
    why = "no report"
    for report in months[0] if months else []:
        rows = "\n".join(report.text).split("\n")
        balance, why = balances(rows, pool)
        if not balance:
            continue
        rate, floating = rates(rows, balance)
        if len(months) > 1 and any(c not in rate for c in balance):
            for later in months[1]:
                after = "\n".join(later.text).split("\n")
                day = later.period.iloc[0]
                rate = {**from_interest(after, in_rows(after), calendar.monthrange(day.year, day.month)[1], rows, balance), **rate}
        classes = sorted(balance, key=order)
        # A class that is owed no interest in a report that prints everyone's has a rate of zero.
        for cls, _, cells in labeled(rows):
            if cls in balance and cls not in rate and len(cells) > 3 and all(re.fullmatch(r"\$?0\.00", c) for c in cells if c):
                rate[cls] = 0.0
        full = fill(rate, floating, classes)
        if missing := [c for c in classes if c not in full]:
            why = f"no rate for {', '.join(missing)}"
            continue
        if wrong := unearned("\n".join(rows), balance, {c: r for c, r in rate.items() if full.get(c) == r}):
            why = f"no interest printed that fits {', '.join(f'{c} at {rate[c]:.3%}' for c in wrong)}"
            continue
        first, held = report.iloc[0], reserve(rows, pool)
        return [{"deal": deal, "class": c, "rank": i + 1, "original": balance[c], "rate": full[c], "floating": full[c] != rate.get(c), "reserve": held, "accession": first.accession, "cik": int(first.cik), "period": first.period} for i, c in enumerate(classes)], ""
    return [], why


def everything(job: tuple) -> dict:
    """One deal's classes, the cash that came from elsewhere, and what its bonds were owed month by month."""
    deal, pool, first, fee = job
    rows, why = one(deal, pool)
    t = pq.read_table(D.REPORTS / f"{deal}.parquet").to_pandas()
    t["period"] = dated(t)
    line = {"deal": deal, "paid_on": None, "accession": ""}
    paid_in = [line | {"month": i + 1, "source": "account", "what": "cash", "amount": x} for i, x in enumerate(supplement(["\n".join(g.text) for _, g in t.groupby("accession")]))]
    for given in contributions(t):
        if given["amount"] is None:                        # a month's fee on the balance the month began with
            began = pq.read_table(DEAL_MONTHS / f"{deal}.parquet", columns=["period", "pool_start"]).to_pandas().set_index("period").pool_start
            given["amount"] = round(float(began[given["period"]]) * fee / 12, 2)
        paid_in.append(line | {"source": "lender", "month": given.pop("period") - first + 1} | given)
    owed = owed_by_month(t, {r["class"]: r["original"] for r in rows}, first) if rows else {}
    return {"rows": rows, "why": why, "paid_in": paid_in, "owed": [{"deal": deal, "month": m, "owed": x} for m, x in owed.items()]}


def build(deals: pd.DataFrame, out: Path = OUT, workers: int = 3) -> tuple[pd.DataFrame, dict[str, str]]:
    work = [(r.deal, r.pool, int(r.first_period), r.servicing_fee) for r in deals.sort_values("deal").itertuples() if (D.REPORTS / f"{r.deal}.parquet").exists()]
    if workers > 1:
        with ProcessPoolExecutor(workers) as pool:
            got = list(pool.map(everything, work, chunksize=4))
    else:
        got = [everything(job) for job in work]
    out.parent.mkdir(parents=True, exist_ok=True)
    t = pd.DataFrame([r for g in got for r in g["rows"]])
    t.to_parquet(out, index=False)
    pd.DataFrame([r for g in got for r in g["paid_in"]], columns=["deal", "month", "source", "what", "amount", "paid_on", "accession"]).to_parquet(out.with_name(PAID_IN.name), index=False)
    pd.DataFrame([r for g in got for r in g["owed"]], columns=["deal", "month", "owed"]).to_parquet(out.with_name(OWED.name), index=False)
    return t, {job[0]: g["why"] for job, g in zip(work, got) if g["why"]}
