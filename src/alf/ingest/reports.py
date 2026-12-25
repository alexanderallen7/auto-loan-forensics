"""Read the monthly deal report (Form 10-D, Exhibit 99) of every lender into the same few numbers.

Each lender has its own layout and some change it over the years. A number is found by the words beside
it and never by its line number, because the numbers move from month to month. Each reader below says, for
one lender, which words mark a line and which number on that line to take.

All dollar amounts are for the reporting period unless the name says otherwise. Recoveries are what the
report counts against losses: money from selling the car plus later collections, after any cost the
report takes out. `other_loss` is principal a court wrote down (a cram down), where a report keeps it
apart from charge-offs, so that net loss is charge-offs plus other losses less recoveries.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass, field

FIELDS = ("pool_original", "loans_original", "pool_start", "pool_end", "loans_end", "charged_off", "other_loss",
          "recovered", "recovery_costs", "net_loss", "cum_net_loss", "cum_net_loss_share", "late_31", "late_61", "late_91", "late_121")
CAME_IN = ("interest", "collected")     # interest, or everything collected where a report has no line for interest
PAID_DOWN = "principal"                 # principal borrowers paid, payoffs included and bought-back loans not. Ally has no line for it
MONEY_IN = (*CAME_IN, PAID_DOWN)

# ----------------------------------------------------------------------------------------------- numbers
NUMBER = re.compile(r"\(?\s*-?\s*\$?\s*\(?\s*-?\s*[\d,]*\.?\d+\s*\)?\s*[%$]?\s*\)?")
DASH = {"-", "–", "—", "$-", "$–", "$—", "$ -", "-0-", "- %", "-%", "—%"}
NOTHING = {"", "n/a", "na", "n.a.", "n/m", "nm", "none", "%", "$", "$n/a"}


def number(cell: str) -> float | None:
    """'$(1,234.50)' is -1234.5, a dash is zero, and anything that is not a number is None."""
    text = cell.strip()
    if text in DASH:
        return 0.0
    squeezed = re.sub(r"(?<=[\d.,])\s+(?=[\d.,)%])", "", text)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+\.\d\d", squeezed):                         # "1.067,394,391.04"
        squeezed = re.sub(r"[.,](?=\d{3}(?!\d))", "", squeezed)
    if not NUMBER.fullmatch(squeezed):
        return None
    digits = re.sub(r"[^\d.]", "", squeezed)
    if digits.count(".") > 1 or not re.search(r"\d", digits):
        return None
    value = float(digits)
    return -value if "(" in squeezed or "-" in squeezed else value


MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS |= {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m} | {"sept": 9}


def dates(text: str) -> list[dt.date]:
    """Every date in a line, whichever way it is written."""
    text = re.sub(r"(?<=\d) (?=\d{0,3}/)|(?<=/) (?=\d)", "", text)              # "1 1/30/2026", "12 /17/2026"
    found = []
    pattern = (r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4}(?=\d?\b)|\d{2}\b)"
               r"|(?P<d2>\d{1,2})[- ](?P<m2>[A-Za-z]{3,9})\.?[- ,]+(?P<y2>\d{4}|\d{2})\b"
               r"|(?P<m3>[A-Za-z]{3,9})\.? (?P<d3>\d{1,2}), ?(?P<y3>\d{4})\b"
               r"|\b(?P<m4>\d{1,2})-(?P<d4>\d{1,2})-(?P<y4>\d{4})\b")
    for hit in re.finditer(pattern, text):
        part = {k.rstrip("234"): v for k, v in hit.groupdict().items() if v}
        month = int(part["m"]) if part["m"].isdigit() else MONTHS.get(part["m"].lower())
        year = int(part["y"]) + (2000 if len(part["y"]) == 2 else 0)
        try:
            found.append(dt.date(year, month, int(part["d"])))
        except (TypeError, ValueError):
            continue
    return found


def month_named(text: str) -> tuple[dt.date, dt.date] | None:
    """'November 2026' is the first and last day of that month. Two months are the first day of one and
    the last day of the other."""
    hits = [(int(y), MONTHS[m.lower()]) for m, y in re.findall(r"\b([A-Za-z]{3,9})\.?[ ,-]+(20\d\d)\b", text)
            if m.lower() in MONTHS]
    if not hits:
        return None
    (y1, m1), (y2, m2) = hits[0], hits[-1]
    return dt.date(y1, m1, 1), dt.date(y2, m2, calendar.monthrange(y2, m2)[1])


# ------------------------------------------------------------------------------------------------- lines
class Page:
    """The lines of one report, searched by their words."""

    def __init__(self, text: str):
        self.lines = _unroll(re.sub("[\u2010\u2011]", "-", text).split("\n"))

    def find(self, pattern: str, after: str | None = None, before: str | None = None, nth: int = 0) -> str | None:
        """What follows the words on the first line that has them, or on the nth such line."""
        want = re.compile(pattern, re.I)
        started = after is None
        opening = re.compile(after, re.I) if after else None
        closing = re.compile(before, re.I) if before else None
        for line in self.lines:
            if not started:
                started = bool(opening.search(line))
                if not started:
                    continue
            elif closing and closing.search(line):
                return None
            hit = want.search(line)
            if hit:
                if nth == 0:
                    return line[hit.end():]
                nth -= 1
        return None

    def values(self, pattern: str, share: bool = False, bare: bool = False, **where) -> list[float | None] | None:
        """The numbers after the words, in order. Percentages are kept apart from amounts, reference marks
        such as {12} or (12) are dropped, and an n/a holds its place."""
        rest = self.find(pattern, **where)
        if rest is None:
            return None
        cells = [c.strip() for c in rest.split("|")][0 if bare else 1:]
        while cells and re.fullmatch(r"\{\s*\w+\s*\}|\(\s*\d{1,3}\s*\)", cells[0]):
            cells = cells[1:]
        out: list[float | None] = []
        for cell in cells:
            value = number(cell)
            if value is None and cell.lower() not in NOTHING:
                continue                                                         # words, a date, a unit
            if value is not None and cell.endswith("%") != share:
                continue
            out.append(value / 100 if share and value is not None else value)
        return out

    def dates(self, pattern: str, **where) -> list[dt.date]:
        rest = self.find(pattern, **where)
        return dates(rest) if rest else []


AMOUNT = re.compile(r"\$?-?\(?\$?[\d,]*\.?\d+\)?%?")


def _unroll(lines: list[str]) -> list[str]:
    """Some reports are pictures with the words behind them, all on one line. There each item reads
    '(8) Charged-off Losses (8) 57 1,051,909.96', which is turned back into one line per item. The items
    are walked in order, because the mark of the next one, '(9)', looks just like a negative amount, and
    the numbers carry on from one page to the next."""
    out: list[str] = []
    last = 0
    for line in lines:
        items = _numbered(line, last) if len(line) > 1500 else []
        if len(items) < 10:
            out.append(line)
            continue
        last = items[-1][0]
        out.append(re.split(rf"\({items[0][0]} ?\)", line[:400])[0])
        out.extend(" | ".join([f"({n})", words, f"({n})", *numbers]) for n, words, numbers in items)
        for bucket in re.finditer(r"\((\d+)\) \(\1\) (\d+-\d+|Total Delinquencies) ([\d,.]+) ([\d,.]+)", line):
            out.append(" | ".join([f"({bucket[1]})", *bucket.groups()[1:]]))
    return out


def _numbered(line: str, last: int = 0) -> list[tuple[int, str, list[str]]]:
    """(number, words, amounts) for each item '(n) words (n) amounts', in order from the one after `last`.
    Up to a dozen numbers in a row can be skipped, because the rows of the note table carry theirs once."""
    out, at, n = [], 0, last
    find = lambda k: re.compile(rf"\({k} ?\) (?=\S)(.{{0,400}}?) ?\({k} ?\)(?= |$)").search(line, at)
    while True:
        n, item = next(((k, hit) for k in range(n + 1, n + 14) if (hit := find(k))), (n, None))
        if not item:
            return out
        at = item.end()
        numbers = []
        for token in line[at:at + 300].split():
            if token == f"({n + 1})" or not AMOUNT.fullmatch(token):
                break
            numbers.append(token)
        out.append((n, item[1].strip(), numbers))


# ----------------------------------------------------------------------------------------------- readers
@dataclass(frozen=True)
class At:
    """One number: the words, and which of the numbers after them. A share is a percentage."""
    words: str
    pick: int = 0
    after: str | None = None
    before: str | None = None
    nth: int = 0
    share: bool = False
    sign: int = 1
    bare: bool = False                 # the line has no words of its own, only numbers
    blank: float | None = None         # what an empty line stands for

    def read(self, page: Page) -> float | None:
        values = page.values(self.words, share=self.share, bare=self.bare, after=self.after, before=self.before,
                             nth=self.nth)
        if values is not None and not any(v is not None for v in values):
            return self.blank
        if not values:
            return None
        try:
            value = values[self.pick]
        except IndexError:
            return None
        return None if value is None else self.sign * value


@dataclass(frozen=True)
class Sum:
    """Several numbers added up. The first has to be there, the rest count as zero when they are not."""
    parts: tuple[At, ...]

    def read(self, page: Page) -> float | None:
        found = [p.read(page) for p in self.parts]
        return None if all(f is None for f in found) else sum(f or 0.0 for f in found)


@dataclass(frozen=True)
class First:
    """The first amount after the words that isn't zero, without its sign: Exeter prints interest as a deduction."""
    words: str

    def read(self, page: Page) -> float | None:
        values = [v for v in page.values(self.words) or [] if v is not None]
        return next((abs(v) for v in values if v), 0.0) if values else None


@dataclass(frozen=True)
class Reader:
    period: tuple                      # ways to find the period: functions of the page
    fields: dict = field(default_factory=dict)

    def read(self, text: str) -> dict:
        page = Page(text)
        out: dict = {"period_start": None, "period_end": None}
        for way in self.period:
            span = way(page)
            if span:
                out["period_start"], out["period_end"] = span
                break
        for name in (*FIELDS, *MONEY_IN):
            spec = self.fields.get(name, ())
            for option in spec if isinstance(spec, tuple) else (spec,):
                value = option.read(page)
                if value is not None:
                    out[name] = value
                    break
            else:
                out[name] = None
        return out


def span(pattern: str, **where):
    """First and last day on one line."""
    def way(page: Page):
        found = page.dates(pattern, **where)
        return (found[0], found[1]) if len(found) > 1 else None
    return way


def ends(first: str, last: str):
    """First day on one line and last day on another."""
    def way(page: Page):
        a, b = page.dates(first), page.dates(last)
        return (a[0], b[0]) if a and b else None
    return way


def month(pattern: str):
    def way(page: Page):
        rest = page.find(pattern)
        return month_named(rest) if rest else None
    return way


def closing_day(pattern: str):
    """Only the last day is printed. The first is taken to be the first of that month."""
    def way(page: Page):
        found = page.dates(pattern)
        return (found[0].replace(day=1), found[0]) if found else None
    return way


def late(first: str, second: str, third: str, fourth: str | None, pick: int, **where) -> dict:
    out = {"late_31": At(first, pick, **where), "late_61": At(second, pick, **where),
           "late_91": At(third, pick, **where)}
    if fourth:
        out["late_121"] = At(fourth, pick, **where)
    return out


def both(*words: str) -> Sum:
    """Payments and payoffs, which many reports print on two lines."""
    return Sum(tuple(At(w) for w in words))


GM = Reader(
    period=(ends(r"Monthly Period Beginning", r"Monthly Period Ending"),),
    fields={
        "interest": First(r"Interest Collections on Receivables during period[^|]*"),
        "principal": both(r"Collections on Receivables outstanding at end of period", r"Collections on Receivables paid off during period"),
        "pool_original": At(r"^Total\b", 1, after=r"Purchases \| Units"),
        "loans_original": (At(r"Original Number of Receivables", 0), At(r"^Total\b", 0, after=r"Purchases \| Units")),
        "pool_start": At(r"Beginning of period Aggregate Principal Balance"),
        "pool_end": At(r"End of period Aggregate Principal Balance"),
        "loans_end": At(r"End of period number of Receivables", -1),
        "charged_off": At(r"Receivables becoming Liquidated Receivables during period"),
        "recovered": At(r"Liquidation Proceeds collected during period"),
        "net_loss": At(r"Net Losses in Period", -1),
        "cum_net_loss": At(r"Aggregate Realized Losses", -1),
        "cum_net_loss_share": At(r"Aggregate Realized Loss Percentage", -1, share=True),
        **late(r"31-60 days", r"61-90 days", r"91-120 days", r"(over|\+) ?120 days", -1),
    })

SANTANDER = Reader(
    period=(ends(r"Collection Period Beginning", r"Collection Period Ending"),),
    fields={
        "interest": First(r"Interest collected on Receivables"),
        "principal": (First(r"(?<!Scheduled )Principal Payments Received"), both(r"Scheduled principal payments received", r"Partial and full prepayments received")),
        "pool_original": (At(r"\} ?Principal Balance of the Receivables"),
                          At(r"^(Total|Initial Purchase)\b", -1, after=r"Purchases \| Units")),
        "loans_original": (At(r"\} ?Number of Receivables"),
                           At(r"^(Total|Initial Purchase)\b", 0, after=r"Purchases \| Units")),
        "pool_start": At(r"\} ?Principal Balance of the Receivables", 1),
        "pool_end": (At(r"\} ?Principal Balance of the Receivables", -1), At(r"End of period aggregate Principal Balance")),
        "loans_end": At(r"\} ?Number of Receivables", -1),
        "charged_off": At(r"Receivables becoming Defaulted Receivables during period", -1, blank=0.0),
        "other_loss": At(r"Cram Down Losses occurring during period", -1),
        "recovered": At(r"Liquidation Proceeds collected during period", -1),
        "net_loss": At(r"\} ?Net losses during period"),
        "cum_net_loss": At(r"Cumulative Net losses since Cut-?off Date \(end of period\)"),
        "cum_net_loss_share": At(r"Cumulative Net Loss Ratio \(Net losses since[^|]*", share=True),
        **late(r"31-60 days", r"61-90 days", r"91-120 days", r"121 ?\+ days( delinquent)?", -1),
    })

EXETER = Reader(
    period=(ends(r"Collection Period Beginning", r"Collection Period Ending"),),
    fields={
        "interest": First(r"amounts allocable to interest and fees"),
        "principal": First(r"Total cash principal amounts"),
        "pool_original": (At(r"(^|\| )Total(?= \|)", -1, after=r"Purchases \| Units"),
                          At(r"Initial Purchase", -1)),
        "loans_original": (At(r"\| Number of Receivables"), At(r"Initial Purchase", 0)),
        "pool_start": At(r"Beginning of period (Aggregate Principal|Pool) Balance"),
        "pool_end": At(r"End of period (Aggregate Principal|Pool) Balance"),
        "loans_end": At(r"\| Number of Receivables", -1),
        "charged_off": At(r"Receivables becoming Liquidated Receivables during period[^|]*", -1),
        "recovered": At(r"Net Liquidation Proceeds collected during period", -1),
        "net_loss": At(r"\| Net losses during period", -1),
        "cum_net_loss": At(r"Net losses since Cut-?off Date \(end of period\)", -1),
        "cum_net_loss_share": At(r"Cumulative net loss ratio(?= \|)", -1, share=True),
        "late_31": At(r"31-60 days", -1), "late_61": At(r"61-90 days", -1),
        "late_91": (At(r"91-120 days", -1), At(r"over 90 days", -1)), "late_121": At(r"over 120 days", -1),
    })

BRIDGECREST = Reader(
    period=(span(r"Collection Period:"),),
    fields={
        "interest": First(r"Collections allocable to interest"),
        "principal": At(r"Total collections allocable to principal[^|]*", -1),
        "pool_original": At(r"Original Pool Balance as of Cut-?off Date"),
        "loans_original": At(r"Number of Receivables at End of Collection Period"),
        "pool_start": At(r"Beginning Pool Balance", -1),
        "pool_end": At(r"Ending Pool Balance[^|]*", -1),
        "loans_end": At(r"Number of Receivables at End of Collection Period", -1),
        "charged_off": At(r"Charged-off Losses ?\(system current period\)", -1),
        "recovered": Sum((At(r"Gross Liquidation Proceeds occurring in the current Collection Period[^|]*", -1),
                          At(r"Less (Net )?Liquidation Expenses incurred in the current Collection Period", -1))),
        "recovery_costs": At(r"Less (Net )?Liquidation Expenses incurred in the current Collection Period", -1, sign=-1),
        "net_loss": (At(r"Net Losses in Period[^|]*", -1),
                     At(r"\bNet Charged-Off Receivables losses occurring in current Collection Period[^|]*", -1)),
        "cum_net_loss": (At(r"Aggregate Realized Losses[^|]*", -1),
                         At(r"aggregate amount of Net Charged-Off Receivables losses as of the last day of the current[^|]*", -1)),
        "cum_net_loss_share": At(r"Aggregate Realized Loss percentage[^|]*", -1, share=True),
        **late(r"\b31-60", r"\b61-90", r"\b91-120", r"\b(121\+|121 ?\+ ?|over 120|> ?120)", -1),
    })

CARMAX = Reader(
    period=(span(r"Collection Period(?= \|)"),),
    fields={
        "interest": First(r"Collections allocable to Finance Charge"),
        "principal": First(r"Collections allocable to Principal"),
        "pool_original": At(r"Initial Pool Balance"),
        "pool_start": At(r"Pool Balance on the close of the last day of the preceding Collection Period"),
        "pool_end": At(r"Pool Balance on the close of the last day of the related Collection Period"),
        "loans_end": At(r"Total number of Receivables outstanding[^|]*"),
        "charged_off": At(r"Defaulted Receivables \(charge-offs\)", -1),
        "recovered": At(r"\| (Liquidation Proceeds \(recoveries\)|Recoveries)", -1, after=r"\(charge-offs\)"),
        "net_loss": At(r"\| Net Losses \(Ln[^|]*", -1),
        "cum_net_loss": At(r"Cumulative Net Losses \(Ln[^|]*", -1),
        "cum_net_loss_share": At(r"Ratio of Cumulative Net Losses to Initial Pool Balance[^|]*", -1, share=True),
        **late(r"31 to 60 days past due", r"61 to 90 days past due", r"91 to 120 days past due",
               r"121 or more days past due", -1),
    })

# Ally prints two balances. In three deals the "principal balance" is a discounted one, and the amount financed
# is what borrowers owe. In the others the two are the same.
_ally = lambda pick: (At(r"Aggregate Amount Financed(?= \| [\d,]+\.\d\d)", pick), At(r"Aggregate Receivables Principal Balance", pick))

ALLY = Reader(
    period=(ends(r"Collection Period, Begin", r"Collection Period, End"), ends(r"^Begin(?= \|)", r"^End(?= \|)")),
    fields={
        "collected": First(r"^Total Collections"),
        "pool_original": _ally(0),
        "loans_original": At(r"Number of Receivables"),
        "pool_start": _ally(1),
        "pool_end": _ally(2),
        "loans_end": At(r"Number of Receivables", 2),
        "net_loss": At(r"^Current(?= \|)", 2, after=r"Number of Units Charged-Off"),
        "cum_net_loss": (At(r"^Totals(?= \|)", 1, after=r"Number of Units Charged-Off"),
                         At(r"^Current(?= \|)", 5, after=r"Number of Units Charged-Off")),
        **late(r"31 ?- ?60( days)?(?= \|)", r"61 ?- ?90( days)?(?= \|)", r"91 ?- ?120( days)?(?= \|)",
               r"> ?120( days)?(?= \|)", 1),
    })

BMW = Reader(
    period=(closing_day(r"Collection Period Ending"),),
    fields={
        "interest": First(r"Interest Collected on Receivables"),
        "principal": both(r"^(Regular Principal Received|Receipts of Scheduled Principal)", r"^(Prepaid Principal Received|Receipts of Pre-?Paid Principal)"),
        "pool_original": At(r"^Pool Balance"),
        "pool_start": At(r"^Pool Balance", 1),
        "pool_end": At(r"^Pool Balance", 2),
        "loans_end": At(r"^Number of Receivables", -1),
        "charged_off": At(r"^Gross Principal Write-offs", -1),
        "recovered": At(r"^Recoveries", -1, after=r"^Write-offs as of the end of the Current Period"),
        "net_loss": At(r"^Net Write-offs", -1),
        "cum_net_loss": At(r"^Cumulative Net Write-offs", -1),
        **late(r"^30-59 Days", r"^60-89 Days", r"^90-119 Days", r"^120 ?\+ Days", -1),
    })

CALIFORNIA = Reader(
    period=(ends(r"Collection Period Start Date", r"Collection Period Ending Date"),),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": At(r"^Principal Collections"),
        "pool_original": At(r"^(Original|Initial) Net Pool Balance"),
        "pool_start": At(r"^Net Pool Balance"),
        "pool_end": (At(r"^Pool Balance"), At(r"^Net Pool Balance", -1)),
        "loans_end": At(r"^Number of Receivables Outstanding"),
        "charged_off": At(r"^Losses"),
        "recovered": At(r"^Recoveries", 0, after=r"^Losses", sign=-1),
        "net_loss": At(r"^Net Losses"),
        "cum_net_loss": At(r"^Net Losses", 1),
        "cum_net_loss_share": At(r"^Cumulative Net Loss Percentage", share=True),
        **late(r"^30 ?- ?59 Days", r"^60 ?- ?89 Days", r"^90 ?\+ Days", None, -1),
    })

CAPITAL_ONE = Reader(
    period=(ends(r"Collection Period Start", r"Collection Period End"),),
    fields={
        "interest": First(r"Interest Collections|Collections of Interest|Interest Payments"),
        "principal": At(r"^Principal Collections"),
        "pool_original": At(r"Cut-?Off Date Net Pool Balance"),
        "pool_start": At(r"^Net Pool Balance", 0, after=r"COLLATERAL POOL BALANCE"),
        "pool_end": At(r"^Net Pool Balance", 1, after=r"COLLATERAL POOL BALANCE"),
        "loans_end": At(r"Number of Receivables? Outstanding", -1),
        "charged_off": At(r"Defaulted Receivables during Collection Period \(Principal Balance\)[^|]*", -1),
        "recovered": At(r"Liquidation Proceeds of Defaulted Receivables[^|]*", -1),
        "net_loss": At(r"Monthly Net Losses[^|]*", -1),
        "cum_net_loss": At(r"Cumulative Net Losses for All Periods", -1),
        "cum_net_loss_share": At(r"Cumulative Net Loss Ratio", -1, share=True),
        **late(r"30-59 Days Delinquent", r"60-89 Days Delinquent", r"90-119 Days Delinquent",
               r"120 ?\+ Days Delinquent", -1),
    })

FIFTH_THIRD = Reader(
    period=(ends(r"Collection Period Beginning Date", r"Collection Period Ending Date"),),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": At(r"^Principal Collections"),
        "pool_original": At(r"(Initial|Original|Cut-?off Date) (Net )?Pool Balance"),
        "pool_start": At(r"^Net Pool Balance"),
        "pool_end": At(r"^Net Pool Balance", -1),
        "loans_end": At(r"Number of Receivables Outstanding"),
        "charged_off": At(r"^Realized Losses for Collection Period"),
        "recovered": At(r"^CHG Off Recoveries for Collection Period"),
        "net_loss": At(r"^Net Loss(es)? for Collection Period"),
        "cum_net_loss": At(r"^Cumulative Losses \(net of recoveries\) for All Collection Periods"),
        "cum_net_loss_share": At(r"^Cumulative Losses \(net of recoveries\) as a % of Initial Pool Balance", share=True),
        "late_31": At(r"Receivables 30\W{0,3}59 Days Delinquent", -1),
        "late_61": At(r"Receivables 60\W{0,3}89 Days Delinquent", -1),
        "late_91": At(r"Receivables 90\W{0,3}119 Days Delinquent", -1),
        "late_121": Sum((At(r"Receivables 120\W{0,3}150 Days Delinquent", -1),
                         At(r"Receivables 150 ?\+ Days Delinquent", -1))),
    })

# The first report of Ford 2020-A covers two months and shows each on its own. The balance and the late loans are
# those at the end of the second, and the losses of both add up.
_second = lambda words, table: (At(words, -1, after=table + r" - May$"), At(words, -1))
_both = lambda words: (Sum(tuple(At(words, -1, after=rf"DELINQUENT RECEIVABLES - {m}$") for m in ("APRIL", "MAY"))), At(words, -1))

FORD = Reader(
    period=(span(r"^Collection Period"), month(r"^Collection Period")),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": both(r"^Principal Collections", r"^Prepayments in Full"),
        "pool_original": At(r"^Initial Pool Balance"),
        "loans_original": At(r"^Initial Pool Balance", 1),
        "pool_start": At(r"^Pool Balance"),
        "pool_end": _second(r"^Pool Balance", r"^Pool Information"),
        "loans_end": _second(r"^Number of Receivables Outstanding", r"^Pool Information"),
        "charged_off": _both(r"^Realized Loss \(Charge-Offs\)"),
        "recovered": At(r"^\(?Recoveries\)?", -1, after=r"^Realized Loss \(Charge-Offs\)"),
        "net_loss": _both(r"^Net Loss for Current Collection Period"),
        "cum_net_loss": At(r"^Cumulative Net Loss for All Collection Periods", -1),
        "cum_net_loss_share": At(r"^Ratio of Cumulative Net Loss for all Collection Periods[^|]*", -1, share=True),
        "late_31": _second(r"^31-60 Days Delinquent", r"DELINQUENT RECEIVABLES"),
        "late_61": _second(r"^61-90 Days Delinquent", r"DELINQUENT RECEIVABLES"),
        "late_91": _second(r"^91-120 Days Delinquent", r"DELINQUENT RECEIVABLES"),
        "late_121": _second(r"^Over 120 Days Delinquent", r"DELINQUENT RECEIVABLES"),
    })

HONDA = Reader(
    period=(lambda page: (lambda f: (f[0], f[1]) if len(f) > 1 else None)(page.dates(r"Collection Period:")),),
    fields={
        "interest": First(r"(?:Simple )?Interest Collections(?= *\|)"),
        "principal": both(r"^Principal Collections(?= \|)", r"^Prepayments in Full"),
        "pool_original": (At(r"^Portfolio Receivable Balance"), At(r"^Total Portfolio Balance")),
        "loans_original": (At(r"^Total Portfolio Balance", 1), At(r"^Remaining Number of Receivables")),
        "pool_start": At(r"^Portfolio Receivable Balance", -2),
        "pool_end": At(r"^Portfolio Receivable Balance", -1),
        "loans_end": At(r"^Remaining Number of Receivables", -1),
        "charged_off": At(r"^Gross Principal Balance on (Defaulted|Liquidated) Receivables", -1),
        "recovered": Sum((At(r"^Liquidation Proceeds", -1, after=r"^Gross Principal Balance on"),
                          At(r"^Recoveries on Previously Defaulted Contracts", -1))),
        "net_loss": At(r"^Aggregate Ne[tw] Losses for Collection Period", -1),
        "cum_net_loss": At(r"^Cumulative Ne[tw] Losses for all Periods", -1),
        **late(r"^31-60 Days Delinquent", r"^61-90 Days Delinquent", r"^91-120 Days Delinquent",
               r"^121 Days or More Delinquent", -1),
    })

HYUNDAI = Reader(
    period=(span(r"^Collection Period"), month(r"^Collection Period")),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": At(r"^Principal Collections"),
        "pool_original": At(r"^Original Pool Balance"),
        "loans_original": At(r"^Original Pool Balance", 1),
        "pool_start": At(r"^Pool Receivables Balance", -2),
        "pool_end": At(r"^Pool Receivables Balance", -1),
        "loans_end": At(r"^Remaining Number of Receivables", -1),
        "charged_off": At(r"^Gross Principal of Charge-Offs", -1, after=r"^Current Charge-Offs"),
        "recovered": At(r"^Recoveries(?= \|)", -1, after=r"^Current Charge-Offs", sign=-1),
        "net_loss": At(r"^Net Loss(?= \|)", -1, after=r"^Current Charge-Offs"),
        "cum_net_loss": At(r"^Net Loss(?= \|)", -1, after=r"^Cumulative Charge-Offs"),
        "cum_net_loss_share": At(r"^Cumulative Net Loss as a % of Initial Pool Balance", -1, share=True),
        **late(r"^30 ?- ?60 Days", r"^61 ?- ?90 Days", r"^91 ?- ?120 Days", r"^121 ?\+ Days", -1),
    })

MERCEDES = Reader(
    period=(span(r"Collection Period \(from[^|]*"),),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": At(r"^Principal Collections(?= \|)"),
        "pool_original": At(r"^Cutoff Date Pool Balance"),
        "loans_original": At(r"^Cutoff Date Pool Balance", 1),
        "pool_start": At(r"^Pool Balance beginning of Collection Period"),
        "pool_end": At(r"^Pool Balance end of Collection Period"),
        "loans_end": At(r"^Pool Balance end of Collection Period", 1),
        "charged_off": At(r"^Principal Gross Losses", 0, after=r"^Loss Statistics"),
        "recovered": Sum((At(r"^Principal Net Liquidation Proceeds", 0, after=r"^Loss Statistics"),
                          At(r"^Principal Recoveries", 0, after=r"^Loss Statistics"))),
        "net_loss": At(r"^Principal Net Loss / \(Gain\)(?= \|)", 0, after=r"^Loss Statistics"),
        "cum_net_loss": At(r"^Principal Net Loss / \(Gain\)(?= \|)", 1, after=r"^Loss Statistics"),
        "cum_net_loss_share": At(r"^Cumulative Principal Net Loss / \(Gain\) as % of Cutoff[^|]*", share=True),
        **late(r"^31-60 Days Delinquent", r"^61-90 Days Delinquent", r"^91-120 Days Delinquent", None, 0),
    })

NISSAN = Reader(
    period=(ends(r"Collection Period Start", r"Collection Period End"), month(r"^for the month of")),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": At(r"^Principal Collections"),
        "pool_original": At(r"^Pool Balance"),
        "pool_start": At(r"^Pool Balance", 1),
        "pool_end": At(r"^Pool Balance", 2),
        "loans_end": (At(r"^Adjusted Pool Balance - End of Period"),
                      At(r"^(?=[\d,]+ \| [\d,.]+$)", after=r"^Adjusted Pool Balance - Beginning of Period", bare=True)),
        "charged_off": At(r"^Principal on Defaulted Receivables"),
        "recovered": At(r"^Principal Recoveries of Defaulted Receivables"),
        "net_loss": At(r"^Monthly Net Losses"),
        "cum_net_loss": At(r"^Cumulative Net Losses for all Periods"),
        **late(r"^31-60 Days Delinquent", r"^61-90 Days Delinquent", r"^91-120 Days Delinquent",
               r"^More than 120 Days", 0),
    })

TOYOTA = Reader(
    period=(lambda page: (lambda f: (f[0], f[1]) if len(f) > 1 else None)(page.dates(r"for the Collection Period")),),
    fields={
        "interest": First(r"Interest Collections|Collections of Interest|Interest Payments"),
        "principal": both(r"^Principal Payments Received", r"^Prepayments in Full"),
        "pool_original": At(r"^Receivables Pool Balance"),
        "loans_original": At(r"^Number of Contracts"),
        "pool_start": At(r"^Receivables Pool Balance", 1),
        "pool_end": At(r"^Receivables Pool Balance", 2),
        "loans_end": At(r"^Number of Contracts", 2),
        "charged_off": At(r"^Gross Principal of Liquidated Receivables"),
        "recovered": Sum((At(r"^Net Liquidation Proceeds Received During the Collection Period", sign=-1),
                          At(r"^Recoveries on Previously Liquidated Contracts", sign=-1))),
        "net_loss": At(r"^Net Credit Losses(?= \|)"),
        "cum_net_loss": At(r"^Net Credit Losses(?= \|)", 1),
        "cum_net_loss_share": At(r"^Cumulative Net Loss Ratio", share=True),
        **late(r"^30-59 Days Delinquent", r"^60-89 Days Delinquent", r"^90-119 Days Delinquent",
               r"^120 or more Days Delinquent", -1),
    })

USAA = Reader(
    period=(ends(r"Collection Period # Beginning Date", r"Collection Period # End Date"),),
    fields={
        "interest": First(r"Interest Collections"),
        "principal": both(r"^Principal Collections", r"^Prepayments in Full"),
        "pool_original": At(r"^Pool Balance \(net\)"),
        "loans_original": At(r"^Number of Receivables"),
        "pool_start": At(r"^Pool Balance \(net\)", 1),
        "pool_end": At(r"^Pool Balance \(net\)", 2),
        "loans_end": At(r"^Number of Receivables", 2),
        "charged_off": At(r"^Principal Balance of Defaulted Receivables"),
        "recovered": At(r"^Principal Recoveries"),
        "net_loss": At(r"^Net Charge-Offs as a \$ amount of EOP Outstandings?"),
        "cum_net_loss_share": At(r"^Cumulative Net Loss Ratio[^|]*", share=True),
        **late(r"^30-59 days", r"^60-89 days", r"^90-119 days", r"^120 ?\+ days", 0),
    })

VOLKSWAGEN = Reader(
    period=(span(r"Collection Period(?= \|)"),),
    fields={
        "interest": First(r"Interest Payments Received"),
        "principal": both(r"(Scheduled )?Principal Payments Received", r"Prepayments of Principal Received"),
        "pool_original": At(r"(^|\| )Net Pool Balance"),
        "loans_original": At(r"Number of Current Contracts"),
        "pool_start": At(r"(^|\| )Net Pool Balance", 1),
        "pool_end": At(r"(^|\| )Net Pool Balance", -1),
        "loans_end": At(r"Number of Current Contracts", -1),
        "charged_off": At(r"Aggregate Outstanding Principal Balance of Charged Off Receivables", -1),
        "recovered": Sum((At(r"Liquidation Proceeds on Related Vehicles", -1),
                          At(r"Recoveries Received on Receivables Previously Charged Off", -1))),
        "net_loss": At(r"Net (Principal|Credit) Losses for Current Collection Period\*?", -1),
        "cum_net_loss": At(r"Cumulative Net (Principal|Credit) Losses\*?(?= \|)", -1),
        "cum_net_loss_share": At(r"Cumulative Net (Loss Ratio|Credit Losses as a % of)[^|]*", -1, share=True),
        **late(r"31 ?- ?60 Days Delinquent", r"61 ?- ?90 Days Delinquent", r"91 ?- ?120 Days Delinquent[^|]*",
               r"(121 ?\+|Over 120) Days Delinquent[^|]*", -1),
    })

YSOC = r"^Yield Supplement Overcollateralization Amount( at)? \d"
WORLD_OMNI = Reader(
    period=(span(r"^Collections Period"),),
    fields={
        "collected": First(r"^Collections(?= *\|)"),
        "principal": At(r"^Principal Payments"),
        "pool_original": At(r"^Aggregate Starting Principal Balance"),
        "loans_original": At(r"^Aggregate Starting Principal Balance", 1),
        "pool_start": Sum((At(r"^Pool Balance at [\d/]+"), At(YSOC + r"[\d/]*"))),
        "pool_end": Sum((At(r"^Pool Balance at [\d/]+", nth=1), At(YSOC + r"[\d/]*", nth=1))),
        "loans_end": At(r"^Pool Balance at [\d/]+", 1, nth=1),
        "charged_off": At(r"^Defaulted Receivables"),
        "recovered": At(r"^Recoveries"),
        "net_loss": At(r"^Aggregate Net Losses/\(Gains\)[^|]*"),
        "cum_net_loss_share": At(r"^Cumulative Net Loss as a % of Aggregate Starting Principal Balance", share=True),
        **late(r"^Past Due 31-60 days", r"^Past Due 61-90 days", r"^Past Due 91-120 days", r"^Past Due 121 ?\+ days", 0),
    })

READERS = {
    "americredit": GM, "gm-financial": GM, "santander-drive": SANTANDER, "drive": SANTANDER, "exeter": EXETER,
    "exeter-select": EXETER, "bridgecrest": BRIDGECREST, "carvana": BRIDGECREST, "carmax": CARMAX,
    "carmax-select": CARMAX, "ally": ALLY, "bmw": BMW, "california-republic": CALIFORNIA, "capital-one": CAPITAL_ONE,
    "fifth-third": FIFTH_THIRD, "ford": FORD, "honda": HONDA, "hyundai": HYUNDAI, "mercedes-benz": MERCEDES,
    "nissan": NISSAN, "toyota": TOYOTA, "usaa": USAA, "volkswagen": VOLKSWAGEN, "porsche": VOLKSWAGEN,
    "world-omni": WORLD_OMNI, "world-omni-select": WORLD_OMNI,
}


FEE_LINE = re.compile(r"\bservic(ing|er) fee\b", re.I)
NOT_THE_FEE = re.compile(r"back-?up|supplemental|unpaid|shortfall|prior", re.I)
FEE_STEP, FEE_RANGE = 0.0005, (0.004, 0.06)


def fee_rate(text: str, pool_start: float | None) -> float | None:
    """The yearly servicing fee a report charges. It is found by its size: an amount on a line about the fee
    that is a round yearly rate, to the nearest 0.05%, of the balance the month opened with."""
    if not pool_start:
        return None
    lines = text.split("\n")
    for i, line in enumerate(lines):
        # Santander prints the fee two lines under its heading.
        wanted = line if not NOT_THE_FEE.search(line) else ""
        if line.strip().lower() == "servicing fee":
            wanted = " | ".join(lines[i + 1:i + 4])
        if not (FEE_LINE.search(line) or "Serv. Strip Amount to Pay" in line):
            continue
        for number in re.findall(r"[\d,]*\d(?:\.\d+)?", wanted):
            rate = float(number.replace(",", "") or 0) * 12 / pool_start
            near = round(rate / FEE_STEP) * FEE_STEP
            if FEE_RANGE[0] <= rate <= FEE_RANGE[1] and abs(rate - near) < 0.00003:
                return round(near, 4)
    return None


def read(lender: str, text: str) -> dict:
    """One report in, the same named numbers out. A number the report does not give is None."""
    return READERS[lender].read(text)


def found(row: dict) -> int:
    return sum(row[name] is not None for name in FIELDS)
