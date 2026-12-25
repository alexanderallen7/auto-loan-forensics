"""Builds excel/Auto_Loan_Deal_Model.xlsx, a deal model with live formulas.

`collect` gathers the data and works every scenario out in Python (dealmodel.py), `write` lays the workbook
out, and exceltools.py has desktop Excel add the PivotTable, recalculate, and prove that the formulas give the
Python version's answer for every deal. The workbook's data sheets hold sums over whole pools only.

One convention runs through it: blue is a number that was typed in or read from a filing, black is a
calculation, green is a link to another sheet, and a yellow cell is one to change.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import xlsxwriter
from xlsxwriter.utility import xl_cell_to_rowcol, xl_col_to_name

from . import config, foresight
from . import dealmodel as M
from .deals import month_end
from .overview import deal_name, judged
from .results import Results, fmt_big, fmt_int, fmt_pct

PATH = config.ROOT / "excel" / "Auto_Loan_Deal_Model.xlsx"
T, SLOTS, LEVELS, FINER = M.MONTHS, 8, len(M.LEVELS), M.BETWEEN       # rows for months, bond classes, loss levels, and the finer ones between two of them
AGES = (12, 24, 36)                                # months at which the bonds still owed are held against the trusts' reports
EVERY = 5                                          # one deal in five has its break-evens searched for exactly
KINDS = {"subprime": "Subprime", "near-prime": "Near-prime", "prime": "Prime"}
START_WITH = "santander-drive-2022-1"
FRONT = ("Start", "Deal", "Plan vs actual", "Cash flow", "Scenarios", "Bonds", "Lenders", "Checks", "Notes")
WORKING = ("Engine", "Break-even", "Chart data")
STORED = ("Deals", "Months", "Plans", "Bond classes", "Python results", "Results")
ONE_PAGE = ("Start", "Deal", "Scenarios", "Bonds", "Lenders")      # printed on one page, so no chart is cut in two
SITE = "https://alexanderallen7.github.io/auto-loan-forensics/"

INK, SECOND, RULE, WASH, SLIP = "#16233F", "#4F5B74", "#C7CFDC", "#F2F5F9", "#FFF1A8"
BLUE, RED, GOLD, AXIS = "#1F5FD1", "#D2391F", "#E39A00", "#A3AEC1"
TYPED, LINK = "#0000FF", "#008000"
FONT = {"font_name": "Arial", "font_size": 10, "font_scheme": "none"}
PIVOT_AT = "B7"                                    # the PivotTable's corner on the Lenders sheet
MONEY, WHOLE, SHARE, SHARE2, TIMES, DAY, MONTH, UNLESS_NONE = '$#,##0;($#,##0);"-"', '#,##0;(#,##0);"-"', '0.0%;(0.0%);"-"', '0.00%;(0.00%);"-"', '0.00"x"', "mmm d, yyyy", "mmm yyyy", "$#,##0;($#,##0);"


@dataclass
class Book:
    """The data sheets, and what the Python version needs to run any of the deals again."""
    deals: pd.DataFrame
    months: pd.DataFrame
    plans: pd.DataFrame
    classes: pd.DataFrame
    twin: pd.DataFrame
    rates: dict[str, M.Rates]
    bonds: dict[str, pd.DataFrame]


# ------------------------------------------------------------------------------------------ the data
def natural(name: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)]


def slug(lender: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", lender.lower()).strip("-")


def in_model(deals: pd.DataFrame) -> pd.DataFrame:
    """The deals whose loan files match their reports, with a credit score to sort their pools by."""
    return deals[deals.reconciles & deals.credit_group.notna()]


def collect(deals: pd.DataFrame, ahead: pd.DataFrame, bonds: pd.DataFrame, told: dict[str, dict], paid_in: pd.DataFrame, owed: pd.DataFrame) -> Book:
    """`paid_in` and `owed` come from the monthly reports too (ingest/bonds.py): cash from outside the loans, and
    what the bonds were still owed."""
    deals = in_model(deals).copy()
    helped, still = dict(list(paid_in.groupby("deal"))), {d: g.set_index("month").owed for d, g in owed.groupby("deal")}
    deals["name"] = [deal_name(r.deal, r.lender, r.lender_name) for r in deals.itertuples()]
    deals["old"] = judged(deals)
    deals = deals.iloc[sorted(range(len(deals)), key=lambda i: natural(deals.name.iloc[i]))].reset_index(drop=True)
    past = {r.deal: M.history(r, helped.get(r.deal)) for r in deals.itertuples()}
    run = M.run_off(deals, past)
    forecasts = {r["deal"]: r for r in ahead.to_dict("records")}
    sold = {d: g.sort_values("rank") for d, g in bonds.groupby("deal")}
    rows, months, plans, classes, twin = [], [], [], [], []
    runs, by_name = {}, {}
    for r in deals.itertuples():
        base = M.base_case(r, past[r.deal], forecasts.get(r.deal), run)
        curve = foresight.published_curve(told.get(r.deal, {}), r.cutoff, r.sold)
        cls = sold.get(r.deal)
        given = helped.get(r.deal)
        held = 0.0 if cls is None or cls.reserve.isna().all() else float(cls.reserve.iloc[0])
        rates = runs[r.name] = M.rates(base, r.pool, r.servicing_fee, int(r.first_months), held)
        if cls is not None:
            by_name[r.name] = cls
        rows.append({"Deal": r.name, "Key": r.deal, "Lender": r.lender_name, "Kind of pool": KINDS[r.credit_group], "Sold": r.sold, "Year sold": str(r.sold.year),
                     "Status": "Ended" if r.ended else "Still reporting", "Old enough to judge": "Yes" if r.old else "No", "Cutoff": r.cutoff,
                     "First month ends": month_end(int(r.first_period)), "First month covers": int(r.first_months), "Loans": int(r.loans), "Balance": round(float(r.pool), 2),
                     "Average rate": r.rate, "Average score": r.score, "Used cars": r.used_share, "Servicing fee": r.servicing_fee, "Balance left": r.pool_left,
                     "Published loss": r.published_life, "Published to early payoff": r.published_to_call, "Reserve account": held, "Net loss": r.net_loss,
                     "Paid in by the lender": 0.0 if given is None else float(given.amount[given.source == "lender"].sum())})
        months.append(pd.DataFrame({"Deal": r.name, "Month": base.month, "Source": base.source, "Opening": base.opening, "Regular principal": base.regular, "Paid off early": base.payoffs,
                                    "Charged off": base.charged_off, "Other changes": base.other, "Closing": base.closing, "Interest": base.interest, "Other cash paid in": base.outside, "Recoveries": base.recovered,
                                    "Bonds owed, reported": base.month.map(still.get(r.deal, pd.Series(dtype=float))).astype(float).where(base.source == "Reported")}))
        if curve is not None:
            plans.append({"Deal": r.name, **{f"M{a}": round(float(curve[a]), 7) for a in range(1, T + 1)}})
        if cls is not None:
            classes += [{"Deal": r.name, "Class": c.Class, "Order": int(c.rank), "Sold for": c.original, "Rate": c.rate, "Floating": "Yes" if c.floating else "No"}
                        for c in cls.rename(columns={"class": "Class"}).itertuples()]
        line = {"Deal": r.name}
        for s in M.SCENARIOS:
            got = M.cash(rates, s, cls)
            line[f"{s.name} net loss"], line[f"{s.name} interest"] = got["net_loss"].sum(), got["interest"].sum()
            paid = M.pay(got, cls) if cls is not None else None
            line[f"{s.name} to principal"] = None if paid is None else paid["paid"][-1]
            line[f"{s.name} left for the lender"] = None if paid is None else paid["left_over"].sum()
            low = M.break_even(rates, cls, s)[0] if cls is not None else np.array([np.nan])
            line[f"{s.name} break-even"] = None if np.isnan(low[-1]) else float(low[-1])
        twin.append(line)
    book = Book(pd.DataFrame(rows), pd.concat(months, ignore_index=True), pd.DataFrame(plans), pd.DataFrame(classes), pd.DataFrame(twin), runs, by_name)
    empty = [c for c in ("Loans", "Balance", "Average rate", "Servicing fee", "Net loss", "First month covers") if book.deals[c].isna().any()]
    if empty or book.months.groupby("Deal").size().max() > T or max(map(len, by_name.values()), default=0) > SLOTS:
        raise ValueError(f"the workbook cannot hold this: missing {empty}, more than {T} months or more than {SLOTS} bond classes")
    return book


def compared(book: Book, every: int = EVERY) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Two looks at the bond model. For each deal: what the base case leaves its bonds owed, less what its trust
    reported, as a share of the pool, and the lowest class's break-even with the simple payment order and with cash
    let go to the lender at the deal's own reported cushion. And for one deal in `every`: each break-even read
    between loss levels beside the exact one."""
    kinds, base = dict(zip(book.deals.Deal, book.deals["Kind of pool"])), M.SCENARIOS[0]
    rows, reads = [], []
    for i, (name, t) in enumerate(book.months.groupby("Deal", sort=False)):
        classes = book.bonds.get(name)
        if classes is None:
            continue
        r = book.rates[name]
        owed = t.set_index("Month")["Bonds owed, reported"].dropna().to_dict()
        ours = M.pay(M.cash(r, base, classes), classes)["owed"].sum(axis=1)
        keep = M.cushion(t[["Month", "Closing", "Source"]].rename(columns=str.lower), owed)
        simple = M.break_even(r, classes, base)[0]
        rows.append({"deal": name, "kind": kinds[name], **{f"owed_{a}": (ours[a - 1] - owed[a]) / r.pool if a in owed else np.nan for a in AGES},
                     "simple": simple[-1], "released": np.nan if keep is None else M.break_even(r, classes, base, keep=keep)[0][-1]})
        if i % every == 0:
            for s in M.SCENARIOS:
                read = simple if s is base else M.break_even(r, classes, s)[0]
                reads += [{"deal": name, "scenario": s.name, "class": k, "read": x, "exact": M.break_even_exactly(r, k, classes, s)} for k, x in enumerate(read)]
    return pd.DataFrame(rows), pd.DataFrame(reads)


def measure(res: Results, book: Book, every: int = EVERY) -> None:
    """How far the simple bond model is from the trusts' own reports, and how closely it reads a break-even."""
    deals, reads = compared(book, every)
    add = lambda key, value, text, note: res.add(f"excel.{key}", value, text, "excel.measure", note)
    points = lambda x: f"{abs(x) * 100:.1f}"
    for age in AGES:
        for kind in KINDS.values():
            part = deals[deals.kind == kind][f"owed_{age}"].dropna()
            if len(part):
                key = f"owed.{age}.{slug(kind)}"
                add(f"{key}.deals", len(part), fmt_int(len(part)), f"{kind.lower()} deals whose report for month {age} says what the bonds are owed")
                add(f"{key}.ahead", float(-part.median()), points(part.median()), f"points of the pool by which the Excel model has paid the bonds down further than the trust's report after {age} months, middle {kind.lower()} deal")
    cost = (deals.simple - deals.released).dropna()
    if len(cost):
        add("cushion.deals", len(cost), fmt_int(len(cost)), "deals whose lowest class's break-even was also worked out with cash let go at the deal's own reported cushion")
        add("cushion.middle", float(cost.median()), f"{cost.median() * 100:.1f}", "points of the pool that takes off the lowest class's break-even, middle deal")
        add("cushion.one_in_twenty", float(cost.quantile(0.95)), f"{cost.quantile(0.95) * 100:.1f}", "points it takes off in the deal that nineteen in twenty stay under")
        add("cushion.most", float(cost.max()), f"{cost.max() * 100:.1f}", "points it takes off where it takes off the most")
    gap = (reads["read"] - reads.exact).dropna()
    add("exact.deals", reads.deal.nunique(), fmt_int(reads.deal.nunique()), "deals whose break-evens were also searched for exactly"), add("exact.compared", len(gap), fmt_int(len(gap)), "break-evens compared with exact ones, in all three scenarios")
    add("exact.close", float((gap.abs() <= 0.0025).mean()), fmt_pct((gap.abs() <= 0.0025).mean(), 1), "share of them within a quarter of a point of the pool")
    add("exact.worst", float(gap.abs().max()), f"{gap.abs().max() * 100:.1f}", "points of the pool the farthest of them was off")


def register(res: Results, deals: pd.DataFrame, book: Book, paid_in: pd.DataFrame | None = None) -> None:
    """The workbook's totals, added up from the deals table and not from the workbook, so that it can be checked."""
    res.drop_prefix("excel.")
    add = lambda key, value, text, note: res.add(f"excel.{key}", value, text, "excel.register", note)
    good = in_model(deals)

    def totals(prefix: str, part: pd.DataFrame) -> None:
        add(f"{prefix}deals", len(part), fmt_int(len(part)), "deals in the Excel model"), add(f"{prefix}loans", int(part.loans.sum()), fmt_int(part.loans.sum()), "loans in the Excel model's deals")
        add(f"{prefix}pool", float(part.pool.sum()), fmt_big(part.pool.sum()), "balance at cutoff of the Excel model's deals")
        add(f"{prefix}net_loss", float(part.net_loss.sum()), fmt_big(part.net_loss.sum()), "net loss so far on the Excel model's deals")

    totals("", good)
    for lender, part in good.groupby("lender_name"):
        totals(f"lender.{slug(lender)}.", part)
    scoreless = int((deals.reconciles & deals.credit_group.isna()).sum())
    add("without_scores", scoreless, fmt_int(scoreless), "deals left out of the Excel model because their loans come without credit scores")
    add("months", len(book.months), fmt_int(len(book.months)), "deal-months in the Excel model, reported and forecast")
    holding = set(book.classes.Deal) if len(book.classes) else set()
    add("with_bonds", len(holding), fmt_int(len(holding)), "deals with their bond classes in the Excel model")
    lenders = book.deals[book.deals.Deal.isin(holding)].Lender.nunique()
    add("lenders_with_bonds", int(lenders), fmt_int(lenders), "lender programs among them")
    paid_in = pd.DataFrame({"deal": [], "source": [], "what": [], "amount": []}) if paid_in is None else paid_in[paid_in.deal.isin(good.deal)]
    lender = paid_in[paid_in.source == "lender"]
    for key, part, note in (("all", paid_in, "cash that reached the trusts from outside their loans"), ("account", paid_in[paid_in.source == "account"], "of it from Honda's yield supplement accounts"), ("lender", lender, "of it from the lender's own affiliate, fees it gave up included"),
                            ("lender_cash", lender[lender.what == "cash"], "of it in cash"), ("lender_fees", lender[lender.what == "fee"], "of it in servicing fees given up")):
        add(f"paid_in.{key}", float(part.amount.sum()), fmt_big(part.amount.sum()), note), add(f"paid_in.{key}_deals", int(part.deal.nunique()), fmt_int(part.deal.nunique()), f"deals: {note}")
    add("with_plan", len(book.plans), fmt_int(len(book.plans)), "deals with a published loss curve in the Excel model")
    for x in M.SCENARIOS:
        name = x.name.lower()
        add(f"scenario.{name}.losses", x.losses, f"{x.losses:g}", f"{x.name}: losses, times the base case"), add(f"scenario.{name}.haircut", x.haircut, fmt_pct(x.haircut, 0), f"{x.name}: share of recoveries that does not come in")
        add(f"scenario.{name}.payoffs", x.payoffs, f"{x.payoffs:g}", f"{x.name}: early payoffs, times the base case")


# -------------------------------------------------------------------------------------- the workbook
class Writer:
    """A thin layer over XlsxWriter: one font, cached formats, and cells named the way Excel names them."""

    def __init__(self, path: Path, first: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.book = xlsxwriter.Workbook(str(path), {"default_format_properties": FONT})
        self.first = first                               # the deal the workbook opens on
        self.formats: dict = {}

    def look(self, **props):
        props = {**FONT, "font_color": "#000000", "valign": "vcenter", **props}
        key = tuple(sorted(props.items()))
        if key not in self.formats:
            self.formats[key] = self.book.add_format(props)
        return self.formats[key]

    def sheet(self, name: str, tab: str):
        ws = self.book.add_worksheet(name)
        ws.hide_gridlines(2), ws.set_tab_color(tab), ws.set_default_row(16)
        ws.set_landscape(), ws.fit_to_pages(1, int(name in ONE_PAGE)), ws.set_paper(1), ws.set_margins(0.4, 0.4, 0.5, 0.5)
        ws.set_footer("&L&8Auto loan deal model&C&8&A&R&8Page &P of &N")
        return ws

    def title(self, ws, words: str, below: str | None = None, size: int = 18) -> None:
        ws.set_row(1, 1.45 * size)
        ws.write("B2", words, self.look(font_size=size, bold=True, font_color=INK))
        if below:
            (ws.write_formula if below.startswith("=") else ws.write)("B3", below, self.look(font_color=SECOND, font_size=11))

    def widths(self, ws, **columns: float) -> None:
        for letters, width in columns.items():
            ws.set_column(":".join((letters.split("_") * 2)[:2]), width)

    def words(self, ws, cell: str, text: str, **props) -> None:
        """A sentence in the sheet's quiet color."""
        ws.write(cell, text, self.look(font_color=SECOND, **props))

    @staticmethod
    def put(ws, *cell_formula_look) -> None:
        """A formula. Excel takes one with INDEX or XLOOKUP for an old one, and shows an @ in it, unless it is
        stored the way current versions store it."""
        *cell, formula, look = cell_formula_look
        if re.search(r"\b(INDEX|XLOOKUP)\(", formula):
            ws.write_dynamic_array_formula(*(cell * 2 if len(cell) == 2 else [f"{cell[0]}:{cell[0]}"]), formula, look)
        else:
            ws.write_formula(*cell, formula, look)

    def pivot(self, field: str) -> str:
        """The PivotTable's grand total of a field."""
        return f'GETPIVOTDATA("{field}",Lenders!${PIVOT_AT[0]}${PIVOT_AT[1:]})'

    def heading(self, ws, cells: str, words: str | list[str], left: tuple[int, ...] = (0,), **props):
        """A heading over a block, or one for each column of a table. Columns of numbers have theirs on the right."""
        first, last = (cells.split(":") + [cells])[:2]
        (row, a), (_, b) = xl_cell_to_rowcol(first), xl_cell_to_rowcol(last)
        one = isinstance(words, str)
        for i, w in enumerate([words] + [""] * (b - a) if one else words):
            ws.write(row, a + i, w, self.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, text_wrap=not one, align="left" if one or i in left else "right", **props))

    def name(self, name: str, ref: str) -> None:
        self.book.define_name(name, f"={ref}")


def table(w: Writer, ws, name: str, frame: pd.DataFrame, top: int, formats: dict[str, str], formulas: dict[str, tuple[str, str]] | None = None) -> None:
    """A data sheet's table. Numbers read from filings are blue, and columns worked out in the sheet are black."""
    formulas = formulas or {}
    headers = [*frame.columns, *formulas]
    plain = w.look(font_color=TYPED)
    head = lambda h: w.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, text_wrap=True, valign="bottom", align="right" if h in formats or h in formulas else "left")
    columns = [{"header": h, "header_format": head(h), **({"formula": formulas[h][0], "format": w.look(num_format=formulas[h][1])} if h in formulas else {})} for h in headers]
    ws.add_table(top, 0, top + len(frame), len(headers) - 1, {"name": name, "columns": columns, "style": None, "autofilter": True})
    for j, h in enumerate(frame.columns):
        look = w.look(font_color=TYPED, num_format=formats[h]) if h in formats else plain
        for i, v in enumerate(frame[h].tolist()):
            if v is None or isinstance(v, float) and v != v:
                continue
            if isinstance(v, dt.date):
                ws.write_datetime(top + 1 + i, j, dt.datetime(v.year, v.month, v.day), look)
            else:
                ws.write(top + 1 + i, j, v, look)
    ws.freeze_panes(top + 1, 1)


def run(res: Results, deals: pd.DataFrame, ahead: pd.DataFrame, bonds: pd.DataFrame, told: dict[str, dict], paid_in: pd.DataFrame, owed: pd.DataFrame, path: Path = PATH) -> Book:
    book = collect(deals, ahead, bonds, told, paid_in, owed)
    register(res, deals, book, paid_in)
    measure(res, book)
    write(path, book, res, max(deals.last_filed))
    return book


def proved(res: Results, proof: dict) -> None:
    """How many of the workbook's numbers were compared with the Python version, and the widest gap."""
    add = lambda key, value, text, note: res.add(f"excel.proved.{key}", value, text, "exceltools.prove", note)
    res.drop_prefix("excel.proved.")
    add("deals", proof["deals"], fmt_int(proof["deals"]), "deals picked one by one in Excel, in all three scenarios"), add("numbers", proof["numbers"], fmt_int(proof["numbers"]), "numbers compared with the Python version")
    add("worst", float(proof["worst"]["dollars"]), "less than a cent" if proof["worst"]["dollars"] < 0.01 else f"${proof['worst']['dollars']:,.2f}", "the widest gap between the two, in dollars")


def write(path: Path, book: Book, res: Results, made: dt.date) -> None:
    names = dict(zip(book.deals.Key, book.deals.Deal))
    w = Writer(path, names.get(START_WITH, book.deals.Deal.iloc[0]))
    w.book.set_properties({"title": "Auto loan deal model", "subject": "Cash flows, losses against plan and break-evens for registered U.S. car loan deals", "author": "Alex Allen", "comments": "Built from public SEC filings"})
    sheets = {n: w.sheet(n, INK) for n in FRONT} | {n: w.sheet(n, BLUE) for n in WORKING} | {n: w.sheet(n, AXIS) for n in STORED}
    data_sheets(w, sheets, book, res)
    inputs(w, sheets, book)
    e = engine(w, sheets["Engine"])
    g = break_even_grid(w, sheets["Break-even"])
    plan_sheet(w, sheets["Plan vs actual"])
    cash_sheet(w, sheets["Cash flow"], e)
    scenario_sheet(w, sheets["Scenarios"], e)
    bond_sheet(w, sheets["Bonds"], e, g, res)
    chart_data(w, sheets["Chart data"], e)
    deal_sheet(w, sheets["Deal"], e)
    lender_sheet(w, sheets["Lenders"], book)
    checks_sheet(w, sheets["Checks"], book, e, g)
    notes_sheet(w, sheets["Notes"], book, res, made)
    start_sheet(w, sheets["Start"], book, res, made)
    charts(w, sheets)
    sheets["Start"].activate()
    w.book.close()


# ---------------------------------------------------------------------------------------- data sheets
TOP = 3                                            # the header row of every data table, counted from zero


def data_sheets(w: Writer, sheets: dict, book: Book, res: Results) -> None:
    title = lambda ws, words, note: (ws.set_row(0, 22), ws.write("A1", words, w.look(font_size=14, bold=True, font_color=INK)), ws.write("A2", note, w.look(font_color=SECOND)))
    money = {c: "#,##0.00;(#,##0.00);\"-\"" for c in ("Opening", "Regular principal", "Paid off early", "Charged off", "Other changes", "Closing", "Interest", "Other cash paid in", "Recoveries", "Bonds owed, reported")}

    ws = sheets["Deals"]
    title(ws, "Deals", "One row for each deal, from its loan files, monthly reports and prospectus. The last four columns are worked out here.")
    reported = 'SUMIFS(Months[{0}],Months[Deal],[@Deal],Months[Source],"Reported")'
    table(w, ws, "Deals", book.deals, TOP, {"Sold": DAY, "Cutoff": DAY, "First month ends": DAY, "Loans": WHOLE, "Balance": MONEY, "Average rate": SHARE2, "Average score": "0", "Used cars": SHARE, "Servicing fee": SHARE2,
                                            "Balance left": SHARE, "Published loss": SHARE2, "Published to early payoff": SHARE2, "Reserve account": MONEY, "Net loss": MONEY, "Paid in by the lender": MONEY},
          {"Net loss share": ("=IF([@Balance]>0,[@[Net loss]]/[@Balance],0)", SHARE2), "Net loss from months": (f"={reported.format('Charged off')}-{reported.format('Recoveries')}", MONEY),
           "Bond classes": ("=COUNTIF(Classes[Deal],[@Deal])", WHOLE), "Months": ("=COUNTIF(Months[Deal],[@Deal])", WHOLE)})
    w.widths(ws, A=26, B=24, C_H=15, I_Z=14, M=18, U_Z=17), ws.set_row(TOP, 30)

    ws = sheets["Months"]
    title(ws, "Months", "Money in and out of each pool, month by month. Rows marked Forecast are this project's forecast for deals still reporting. The last column is what the trust's report says its bonds are owed, and is empty where that can't be read.")
    table(w, ws, "Months", book.months, TOP, {"Month": "0", **money})
    w.widths(ws, A=26, B_C=11, D_M=18)

    ws = sheets["Plans"]
    title(ws, "Plans", "The loss assumption each lender published with the deal: cumulative net loss, share of the balance at cutoff, by months since the cutoff.")
    plans = book.plans if len(book.plans) else pd.DataFrame([{"Deal": "none", **{f"M{a}": 0.0 for a in range(1, T + 1)}}])
    table(w, ws, "Plans", plans, TOP, {f"M{a}": SHARE2 for a in range(1, T + 1)})
    w.widths(ws, A=26), ws.set_column(1, T, 8)

    ws = sheets["Bond classes"]
    title(ws, "Bond classes", "What each class was sold for and its interest rate, from the deal's first monthly report. A floating class uses the rate of the fixed class sold beside it.")
    table(w, ws, "Classes", book.classes, TOP, {"Sold for": MONEY, "Rate": "0.000%", "Order": "0"})
    w.widths(ws, A=26, B_C=10, D_F=17)

    ws = sheets["Python results"]
    title(ws, "Python results", "The same model written in Python (src/alf/dealmodel.py), run with the scenario settings this workbook came with. The Checks sheet compares the two.")
    formats = {c: (SHARE2 if "break-even" in c else MONEY) for c in book.twin.columns if c != "Deal"}
    table(w, ws, "Twin", book.twin, TOP, formats)
    w.widths(ws, A=26), ws.set_column(1, len(book.twin.columns), 17), ws.set_row(TOP, 30)

    ws = sheets["Results"]
    title(ws, "Results", "Numbers copied from RESULTS.md, the project's list of every published number, by the name they have there.")
    keep = [f"deal.{k}.{what}" for k in book.deals.Key for what in ("loans", "pool", "net_loss", "published_life", "published_to_call")]
    keep += [k for k in sorted(res.entries) if k.startswith("excel.")]
    have = [k for k in keep if k in res.entries]
    table(w, ws, "Results", pd.DataFrame({"Name": have, "Value": [res.value(k) for k in have], "As published": [res.text(k) for k in have], "What it is": [res.entries[k].get("note", "") for k in have]}), TOP, {"Value": "#,##0.00####"})
    w.widths(ws, A=48, B_C=22, D=80)


def inputs(w: Writer, sheets: dict, book: Book) -> None:
    """The names every formula uses."""
    n = len(book.deals)
    w.name("Deal_list", f"Deals!$A${TOP + 2}:$A${TOP + 1 + n}")
    for name, ref in {"Deal_picked": "Deal!$C$5", "Scenario_picked": "Deal!$C$6", "Flag_above": "'Plan vs actual'!$E$6", "Scenario_number": "Engine!$C$4", "Balance_at_cutoff": "Engine!$C$5", "Fee_a_year": "Engine!$C$6",
                      "First_month_covers": "Engine!$C$7", "First_row": "Engine!$C$8", "Months_reported": "Engine!$C$9", "Months_in_base": "Engine!$C$10", "Opening_balance": "Engine!$C$11", "Bought_at": "Engine!$C$12",
                      "Reserve_account": "Engine!$C$13", "Plan_row": "Engine!$C$14", "Loss_multiple": "Scenarios!$C$8:$E$8", "Recovery_haircut": "Scenarios!$C$9:$E$9", "Payoff_speed": "Scenarios!$C$10:$E$10",
                      "Scenario_names": "Scenarios!$C$7:$E$7", "Bond_sold_for": f"Bonds!$C$9:$C${8 + SLOTS}", "Bond_rate": f"Bonds!$D$9:$D${8 + SLOTS}", "Bond_through": f"Bonds!$E$9:$E${8 + SLOTS}",
                      "Bonds_total": f"Bonds!$C${9 + SLOTS}", "Lowest_pays": "'Break-even'!$C$9", "Checks_result": "Checks!$C$5"}.items():
        w.name(name, ref)


# --------------------------------------------------------------------------------------------- engine
ROW = 20                                           # the first month's row on the Engine sheet, as Excel counts
RATES = [("Regular principal", "Regular principal"), ("Paid off early", "Paid off early"), ("Charged off", "Charged off"), ("Other changes", "Other changes"), ("Interest", "Interest"), ("Other cash paid in", "Other cash paid in"), ("Recoveries", "Recoveries")]
FLOWS = ["Opening balance", "Regular principal", "Paid off early", "Charged off", "Other changes", "Bought at the end", "Closing balance", "Interest", "Other cash paid in", "Recoveries", "Servicing fee", "Cash after the fee", "Net loss",
         "From the reserve account", "Bond interest", "Principal paid, running total", "Left for the lender"]


@dataclass
class Engine:
    """Where things are on the Engine sheet."""
    block: list[dict[str, str]]                    # for each scenario, the column of each flow
    first: int = ROW
    last: int = ROW + T - 1

    def cells(self, scenario: int, flow: str) -> str:
        c = self.block[scenario][flow]
        return f"Engine!${c}${self.first}:${c}${self.last}"

    def picked(self, flow: str, row: int) -> str:
        """The picked scenario's value on one row."""
        return "CHOOSE(Scenario_number," + ",".join(f"Engine!{self.block[k][flow]}{row}" for k in range(3)) + ")"


def lookup(column: str) -> str:
    return f"_xlfn.XLOOKUP(Deal_picked,Deals[Deal],Deals[{column}])"


def engine(w: Writer, ws) -> Engine:
    w.widths(ws, A=2, B=32, C=16), ws.set_column(3, 80, 15)
    w.title(ws, "Engine")
    w.words(ws, "E2", "The three scenarios month by month. Nothing here is typed in. The deal comes from the Deal sheet and the settings from Scenarios.")
    facts = [("Scenario picked, 1 to 3", "=MATCH(Scenario_picked,Scenario_names,0)", "0", INK), ("Balance at cutoff", "=" + lookup("Balance"), MONEY, LINK), ("Servicing fee, a year", "=" + lookup("Servicing fee"), SHARE2, LINK),
             ("Months the first report covers", "=" + lookup("First month covers"), "0", LINK), ("First row on the Months sheet", "=MATCH(Deal_picked,Months[Deal],0)", WHOLE, LINK),
             ("Months reported", '=COUNTIFS(Months[Deal],Deal_picked,Months[Source],"Reported")', "0", LINK), ("Months in the base case", "=COUNTIF(Months[Deal],Deal_picked)", "0", LINK),
             ("Opening balance", "=INDEX(Months[Opening],First_row)", MONEY, LINK), ("Balance the lender buys the rest at", "=INDEX(Months[Closing],First_row+Months_in_base-1)", MONEY, LINK),
             ("Reserve account", "=" + lookup("Reserve account"), MONEY, LINK), ("Row on the Plans sheet, 0 if none", "=IFERROR(MATCH(Deal_picked,Plans[Deal],0),0)", "0", LINK)]
    for i, (label, formula, shape, color) in enumerate(facts):
        ws.write(3 + i, 1, label, w.look())
        w.put(ws, 3 + i, 2, formula, w.look(num_format=shape, font_color=color))
    head = w.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, text_wrap=True, valign="bottom")
    group = w.look(bold=True, font_color="#FFFFFF", bg_color=INK)
    top = ROW - 2                                     # the heading row, counted from zero
    ws.set_row(top, 42)
    for j, words in enumerate(("Month", "Fee for the month")):
        ws.write(top, 1 + j, words, head)
    ws.write(top - 3, 1, "Average of the last six months", w.look())
    raw, used = 3, 3 + len(RATES)
    ws.merge_range(top - 1, raw, top - 1, used - 1, "Rates in the base case, share of the month's opening balance", group)
    ws.merge_range(top - 1, used, top - 1, used + len(RATES) - 1, "Rates used: past the base case, the last six months' average", group)
    for j, (words, _) in enumerate(RATES):
        ws.write(top, raw + j, words, head), ws.write(top, used + j, words, head)
        c = xl_col_to_name(raw + j)
        w.put(ws, top - 3, raw + j, f"=AVERAGE(INDEX({c}{ROW}:{c}{ROW + T - 1},MAX(1,Months_in_base-{M.LATELY - 1})):INDEX({c}{ROW}:{c}{ROW + T - 1},Months_in_base))", w.look(num_format=SHARE2))
    share, dollars = w.look(num_format='0.000%;(0.000%);"-"'), w.look(num_format=MONEY)
    pulled = w.look(num_format='0.000%;(0.000%);"-"', font_color=LINK)
    for t in range(T):
        r = ROW + t
        ws.write_number(r - 1, 1, t + 1, w.look(num_format="0", align="left"))
        w.put(ws, r - 1, 2, f"=Fee_a_year/12*{'First_month_covers' if t == 0 else 1}", share)
        for j, (_, column) in enumerate(RATES):
            w.put(ws, r - 1, raw + j, f'=IF($B{r}<=Months_in_base,INDEX(Months[{column}],First_row+$B{r}-1)/MAX(INDEX(Months[Opening],First_row+$B{r}-1),0.01),"")', pulled)
            w.put(ws, r - 1, used + j, f"=IF($B{r}<=Months_in_base,{xl_col_to_name(raw + j)}{r},{xl_col_to_name(raw + j)}${top - 2})", share)
    rate = {words: xl_col_to_name(used + j) for j, (words, _) in enumerate(RATES)}
    blocks = []
    for k in range(3):
        start = used + len(RATES) + 1 + k * (len(FLOWS) + 1)
        c = {f: xl_col_to_name(start + j) for j, f in enumerate(FLOWS)}
        blocks.append(c)
        ws.set_column(start - 1, start - 1, 2)
        ws.merge_range(top - 1, start, top - 1, start + len(FLOWS) - 1, "", group)
        w.put(ws, top - 1, start, f"=INDEX(Scenario_names,{k + 1})", group)
        multiple, haircut, speed = (f"INDEX({n},{k + 1})" for n in ("Loss_multiple", "Recovery_haircut", "Payoff_speed"))
        for j, f in enumerate(FLOWS):
            ws.write(top, start + j, f, head)
            w.put(ws, top - 2, start + j, f"=SUM({xl_col_to_name(start + j)}{ROW}:{xl_col_to_name(start + j)}{ROW + T - 1})" if f not in ("Opening balance", "Closing balance", "Principal paid, running total") else '=""', w.look(num_format=MONEY, bold=True))
        for t in range(T):
            r, o = ROW + t, f"{c['Opening balance']}{ROW + t}"
            at = lambda f: f"{c[f]}{r}"
            before = lambda f: f"{c[f]}{r - 1}"
            left = f"MAX(0,{o}-{at('Regular principal')}-{at('Paid off early')}-{at('Charged off')}-{o}*{rate['Other changes']}{r})"
            came = f"{at('Regular principal')}+{at('Paid off early')}+{at('Interest')}+{at('Other cash paid in')}+{at('Recoveries')}-{at('Servicing fee')}"
            paid = "0" if t == 0 else before("Principal paid, running total")
            clears = f"{paid}+MAX(0,{came}+{left}+Reserve_account)-{coupon(paid)}>=Bonds_total-0.5"
            formula = {
                "Opening balance": "=Opening_balance" if t == 0 else f"={before('Closing balance')}",
                "Regular principal": f"={o}*{rate['Regular principal']}{r}",
                "Paid off early": f"=MIN({o}-{at('Regular principal')},{o}*{rate['Paid off early']}{r}*{speed})",
                "Charged off": f"=MIN({o}-{at('Regular principal')}-{at('Paid off early')},{o}*{rate['Charged off']}{r}*{multiple})",
                "Other changes": f"={o}-{at('Regular principal')}-{at('Paid off early')}-{at('Charged off')}-{left}",
                "Bought at the end": f"={left}" if t == T - 1 else f"=IF($B{r}<Months_in_base,0,IF({left}>Bought_at+0.5,0,IF({clears},{left},0)))",
                "Closing balance": f"={left}-{at('Bought at the end')}",
                "Interest": f"={o}*{rate['Interest']}{r}",
                "Other cash paid in": f"={o}*{rate['Other cash paid in']}{r}",
                "Recoveries": f"={o}*{rate['Recoveries']}{r}*{multiple}*(1-{haircut})*IF({o}*{rate['Charged off']}{r}*{multiple}>0,{at('Charged off')}/({o}*{rate['Charged off']}{r}*{multiple}),1)",
                "Servicing fee": f"={o}*$C{r}",
                "Cash after the fee": f"={came}+{at('Bought at the end')}",
                "Net loss": f"={at('Charged off')}-{at('Recoveries')}",
                "From the reserve account": f"=IF(AND({o}>0,{at('Closing balance')}<=0),Reserve_account,0)",
                "Bond interest": f"=MIN(MAX({at('Cash after the fee')}+{at('From the reserve account')},0),{coupon(paid)})",
                "Principal paid, running total": f"={paid}+MAX({at('Cash after the fee')}+{at('From the reserve account')},0)-{at('Bond interest')}",
                "Left for the lender": f"=MAX(0,{at('Principal paid, running total')}-Bonds_total)-{'0' if t == 0 else 'MAX(0,' + before('Principal paid, running total') + '-Bonds_total)'}",
            }
            for j, f in enumerate(FLOWS):
                w.put(ws, r - 1, start + j, formula[f], dollars)
    ws.freeze_panes(ROW - 1, 3)
    return Engine(blocks)


def coupon(paid: str) -> str:
    """A month's interest on what every class is still owed once `paid` has gone to principal from the top."""
    owed = f"(Bond_through-{paid})"
    return f"SUMPRODUCT(Bond_rate,({owed}>0)*(({owed}<Bond_sold_for)*{owed}+({owed}>=Bond_sold_for)*Bond_sold_for))/12"


# ----------------------------------------------------------------------------------- break-even grid
GRID_ROW = 15                                      # the first month's row on the Break-even sheet, under the opening line
EXTRA_CASH = "Interest and other cash, less fee"
HELP = ["Share paid down", "Share left to lose", "Charged off", "Other changes", EXTRA_CASH, "Recovered of a loss", "Recovered with no loss"]


@dataclass
class Grid:
    levels: str                                    # the cells holding the loss tried, share of the balance
    results: str                                   # what the pool then lost, share of the balance
    paid: str                                      # cash that reached principal by the end
    multiples: str
    extra_paid: str                                # the same for the picked scenario, to check against the Engine
    extra_loss: str


def break_even_grid(w: Writer, ws) -> Grid:
    """Two columns for each level of loss: the pool's balance and the principal paid so far. Payoff speed and
    recoveries are the picked scenario's. Nine more levels lie between the two the lowest class falls between. The
    last pair runs the picked scenario itself, as a check."""
    w.widths(ws, A=2, B=40), ws.set_column(2, 2 + len(HELP) + 2 * (LEVELS + FINER + 1), 15)
    w.title(ws, "Break-even")
    w.words(ws, "E2", "The pool and the bonds at one level of loss after another. The Bonds sheet reads each class's break-even from them.")
    head = w.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, text_wrap=True, valign="bottom")
    labels = ["Loss tried, share of the balance at cutoff", "Times the base case's losses", "Net loss that gives, share of the balance", "Cash that reached principal"]
    for i, words in enumerate(labels):
        ws.write(4 + i, 1, words, w.look(bold=i > 1))
    ws.write(8, 1, "Levels that pay the lowest class in full", w.look())
    w.put(ws, 8, 2, f"={levels_paid(FIRST_PASS, 'Bonds_total', LEVELS, 'Bonds!')}", w.look(num_format="0"))
    ws.set_row(GRID_ROW - 3, 42)
    ws.write(GRID_ROW - 3, 1, "Month", head), ws.write(GRID_ROW - 2, 1, "Start", w.look())
    for j, words in enumerate(HELP):
        ws.write(GRID_ROW - 3, 2 + j, words, head)
    h = {words: xl_col_to_name(2 + j) for j, words in enumerate(HELP)}
    first, last = GRID_ROW, GRID_ROW + T - 1
    speed, haircut = "INDEX(Payoff_speed,Scenario_number)", "INDEX(Recovery_haircut,Scenario_number)"
    used = {words: xl_col_to_name(3 + len(RATES) + j) for j, (words, _) in enumerate(RATES)}
    share, dollars = w.look(num_format='0.000%;(0.000%);"-"'), w.look(num_format=MONEY)
    for t in range(T):
        r, s = GRID_ROW + t, ROW + t
        link = lambda words: f"Engine!{used[words]}{s}"
        ws.write_number(r - 1, 1, t + 1, w.look(num_format="0", align="left"))
        formulas = {"Share paid down": f"={link('Regular principal')}+MIN(1-{link('Regular principal')},{link('Paid off early')}*{speed})", "Share left to lose": f"=1-{h['Share paid down']}{r}", "Charged off": f"={link('Charged off')}",
                    "Other changes": f"={link('Other changes')}", EXTRA_CASH: f"={link('Interest')}+{link('Other cash paid in')}-Engine!C{s}", "Recovered of a loss": f"=IF({link('Charged off')}>0,{link('Recoveries')}*(1-{haircut})/{link('Charged off')},0)",
                    "Recovered with no loss": f"=IF({link('Charged off')}>0,0,{link('Recoveries')}*(1-{haircut}))"}
        for j, words in enumerate(HELP):
            w.put(ws, r - 1, 2 + j, formulas[words], share)
    pairs = []
    start = 2 + len(HELP) + 1
    ws.set_column(start - 1, start - 1, 2)
    at = lambda words, r: f"${h[words]}{r}"
    span = lambda words: f"${h[words]}${first}:${h[words]}${last}"
    first_levels = f"${xl_col_to_name(start)}$5:${xl_col_to_name(start + 2 * (LEVELS - 1))}$5"
    level = lambda nth: f"INDEX({first_levels},2*{nth}-1)"
    for k in range(LEVELS + FINER + 1):
        b, c = xl_col_to_name(start + 2 * k), xl_col_to_name(start + 2 * k + 1)
        pairs.append((b, c))
        if k < LEVELS + FINER:
            if k < LEVELS:
                ws.write_number(4, start + 2 * k, M.LEVELS[k], w.look(num_format=SHARE, font_color=TYPED))
            else:
                w.put(ws, 4, start + 2 * k, f"=IF(OR(Lowest_pays=0,Lowest_pays={LEVELS}),0,{level('Lowest_pays')}+({level('(Lowest_pays+1)')}-{level('Lowest_pays')})*{k - LEVELS + 1}/{FINER + 1})", w.look(num_format=SHARE2))
            w.put(ws, 5, start + 2 * k, f"=IF(SUM({ENGINE_NET})>0,{b}5/(SUM({ENGINE_NET})/Balance_at_cutoff),0)", w.look(num_format=TIMES))
        else:
            ws.write(4, start + 2 * k, "Picked scenario", w.look(bold=True))
            w.put(ws, 5, start + 2 * k, "=INDEX(Loss_multiple,Scenario_number)", w.look(num_format=TIMES))
        ws.write(GRID_ROW - 3, start + 2 * k, "Balance", head), ws.write(GRID_ROW - 3, start + 2 * k + 1, "Principal paid, running total", head)
        w.put(ws, GRID_ROW - 2, start + 2 * k, "=Opening_balance", dollars), ws.write_number(GRID_ROW - 2, start + 2 * k + 1, 0, w.look(num_format=MONEY))
        for t in range(T):
            r = GRID_ROW + t
            was, paid = f"{b}{r - 1}", f"{c}{r - 1}"
            lost = f"MIN({at('Share left to lose', r)},{at('Charged off', r)}*{b}$6)"
            rest = f"MAX(0,{at('Share left to lose', r)}-{lost}-{at('Other changes', r)})"
            came = f"{was}*({at('Share paid down', r)}+{rest}+{at(EXTRA_CASH, r)}+{at('Recovered with no loss', r)}*{b}$6+{at('Recovered of a loss', r)}*{lost})"
            clears = f"{paid}+MAX(0,{came}+Reserve_account)-{coupon(paid)}>=Bonds_total-0.5"
            w.put(ws, r - 1, start + 2 * k, "=0" if t == T - 1 else f"=IF($B{r}<Months_in_base,{was}*{rest},IF({was}*{rest}>Bought_at+0.5,{was}*{rest},IF({clears},0,{was}*{rest})))", dollars)
            got = f"{came}-{b}{r}+IF(AND({was}>0,{b}{r}<=0),Reserve_account,0)"
            w.put(ws, r - 1, start + 2 * k + 1, f"={paid}+MAX(0,MAX(0,{got})-{coupon(paid)})", dollars)
        cap, off = span("Share left to lose"), f"{span('Charged off')}*{b}$6"
        w.put(ws, 6, start + 2 * k, f"=SUMPRODUCT({b}{first - 1}:{b}{last - 1},(({cap}<{off})*{cap}+({cap}>={off})*{off})*(1-{span('Recovered of a loss')})-{span('Recovered with no loss')}*{b}$6)/Balance_at_cutoff", w.look(num_format=SHARE2, bold=True))
        w.put(ws, 7, start + 2 * k, f"={c}{last}", w.look(num_format=MONEY, bold=True))
    ws.freeze_panes(GRID_ROW - 1, 2)
    pick = lambda row: ",".join(f"'Break-even'!{b}{row}" for b, _ in pairs[:-1])
    x = pairs[-1][0]
    return Grid(pick(5), pick(7), pick(8), pick(6), f"'Break-even'!{x}8", f"'Break-even'!{x}7")


FIRST_PASS, SECOND_PASS = (9, 8 + LEVELS), (11 + LEVELS, 10 + LEVELS + FINER)      # their rows on the Bonds sheet


def levels_paid(rows: tuple[int, int], need: str, most: int, sheet: str = "") -> str:
    """How many levels come before the first one that leaves `need` short. (Counting every level that pays is not the
    same: where a pool is wiped out within months, its total loss can come down again at the highest levels.)"""
    return f"IFERROR(MATCH(1,INDEX(--({sheet}$O${rows[0]}:$O${rows[1]}<{need}-0.5),0),0)-1,{most})"


ENGINE_NET = "Engine!${0}${1}:${0}${2}".format(xl_col_to_name(3 + 2 * len(RATES) + 1 + FLOWS.index("Net loss")), ROW, ROW + T - 1)


# ---------------------------------------------------------------------------------------- front sheets
PICKED = '=Deal_picked&", "&LOWER(Scenario_picked)&" scenario"'
PLAN_ROW = 14                                      # the heading row on Plan vs actual


def plan_sheet(w: Writer, ws) -> None:
    w.widths(ws, A=2, B_C=10, D=11, E_G=14, H=10, I=17, J_L=15, M=10, N=17, O=3)
    w.title(ws, "Plan vs actual", "=Deal_picked")
    w.words(ws, "B5", "The plan is the loss assumption the lender published when it sold the deal, an accounting input and not a promise. Actual is the net loss in the deal's monthly reports.")
    ws.write("B6", "Flag a gap of more than", w.look())
    ws.write("E6", 0.10, w.look(num_format="0%", font_color=TYPED, bg_color=SLIP, border=1, border_color=AXIS)), ws.write("F6", "of the plan", w.look())
    ws.data_validation("E6", {"validate": "decimal", "criteria": "between", "minimum": 0, "maximum": 10, "error_title": "Flags", "error_message": "Enter a share, such as 10%."})
    w.put(ws, "B8", '=IF(Plan_row=0,"The lender published no loss curve for this deal, so there is no plan to compare with.",IF(J12<=0,"The published curve shows no losses yet at this age.",IF(ABS(M12)<0.005,"Through the last report, losses are in line with the published curve.","Through the last report, losses are "&TEXT(ABS(M12),"0%")&IF(L12>0," above"," below")&" the published curve.")))',
                     w.look(bold=True, font_size=12, font_color=INK))
    band = w.look(bold=True, font_color="#FFFFFF", bg_color=INK, align="center")
    ws.merge_range("E10:I10", "Month by month", band), ws.merge_range("J10:N10", "Running total", band)
    names = ["Plan", "Actual", "Over (under) plan", "Over (under), %", "  Flag"]
    w.heading(ws, f"B{PLAN_ROW}:N{PLAN_ROW}", ["Month", "Month end", "Months since cutoff", *names, *names], (0, 1, 2, 7, 12), valign="bottom")
    ws.set_row(PLAN_ROW - 1, 30)
    r0, r1 = PLAN_ROW + 1, PLAN_ROW + T
    line = dict(bold=True, bg_color=WASH, bottom=1, bottom_color=INK)
    money, share, words = w.look(num_format=MONEY, **line), w.look(num_format=SHARE, **line), w.look(**line)
    ws.write("B12", "Through the last report", words), ws.write("C12", "", words), ws.write("D12", "", words)
    none = lambda formula: f'=IF(Plan_row=0,"",{formula})'
    for cell, formula, look in (("E12", none(f'SUMIFS(E{r0}:E{r1},B{r0}:B{r1},"<="&Months_reported)'), money), ("F12", f"=SUM(F{r0}:F{r1})", money), ("G12", none("F12-E12"), money), ("H12", none("IF(E12>0,G12/E12,0)"), share),
                                ("I12", none(f'"  "&COUNTIF(I{r0}:I{r1},"Over")&" over"'), words), ("J12", none(f"INDEX(J{r0}:J{r1},Months_reported)"), money), ("K12", f"=INDEX(K{r0}:K{r1},Months_reported)", money),
                                ("L12", none("K12-J12"), money), ("M12", none("IF(J12>0,L12/J12,0)"), share), ("N12", none(f'"  "&COUNTIF(N{r0}:N{r1},"Over")&" over"'), words)):
        w.put(ws, cell, formula, look)
    money, link, share, count = w.look(num_format=MONEY), w.look(num_format=MONEY, font_color=LINK), w.look(num_format=SHARE), w.look(num_format="0", align="left")
    for t in range(T):
        r = r0 + t
        ws.write_number(r - 1, 1, t + 1, count)
        w.put(ws, r - 1, 2, f"=EOMONTH({lookup('First month ends')},{t})", w.look(num_format=MONTH, align="left", font_color=LINK))
        w.put(ws, r - 1, 3, f"=B{r}-1+First_month_covers", count)
        w.put(ws, r - 1, 9, none(f"INDEX(Plans[[M1]:[M{T}]],Plan_row,MIN({T},D{r}))*Balance_at_cutoff"), link)
        w.put(ws, r - 1, 4, none(f"J{r}" + ("" if t == 0 else f"-J{r - 1}")), money)
        w.put(ws, r - 1, 5, f'=IF(B{r}<=Months_reported,INDEX(Months[Charged off],First_row+B{r}-1)-INDEX(Months[Recoveries],First_row+B{r}-1),"")', link)
        w.put(ws, r - 1, 10, f'=IF(B{r}<=Months_reported,SUM(F${r0}:F{r}),"")', money)
        blank = f"OR(Plan_row=0,B{r}>Months_reported)"
        for first, plan, actual, gap, part in ((6, "E", "F", "G", "H"), (11, "J", "K", "L", "M")):
            w.put(ws, r - 1, first, f'=IF({blank},"",{actual}{r}-{plan}{r})', money)
            w.put(ws, r - 1, first + 1, f'=IF({blank},"",IF({plan}{r}>0,{gap}{r}/{plan}{r},0))', share)
            w.put(ws, r - 1, first + 2, f'=IF({blank},"",IF({plan}{r}<=0,"No loss planned",IF({part}{r}>Flag_above,"Over",IF({part}{r}<-Flag_above,"Under","On plan"))))', w.look(indent=1))
    for cells in (f"I{r0}:I{r1}", f"N{r0}:N{r1}"):
        ws.conditional_format(cells, {"type": "cell", "criteria": "==", "value": '"Over"', "format": w.book.add_format({"font_color": RED, "bold": True, "bg_color": "#FBE9E5"})})
        ws.conditional_format(cells, {"type": "cell", "criteria": "==", "value": '"Under"', "format": w.book.add_format({"font_color": BLUE, "bold": True, "bg_color": "#E8F0FC"})})
    ws.freeze_panes(PLAN_ROW, 4), ws.repeat_rows(PLAN_ROW - 1)


CASH_ROW = 11                                      # the first month's row on Cash flow
CASH = [f for f in FLOWS if f != "Principal paid, running total"]


def cash_sheet(w: Writer, ws, e: Engine) -> None:
    n = len(CASH)
    w.widths(ws, A=2, B_C=10, D=11), ws.set_column(4, 5 + n, 14.5)
    w.title(ws, "Cash flow", PICKED)
    w.words(ws, "B5", "Money in and out of the pool each month, and who gets it. Reported months come from the deal's filings. Forecast months are this project's own, and any month after those repeats the last six months' rates.")
    w.words(ws, "B6", "A scenario changes the reported months too. It asks what the whole deal would have paid had losses run at another level from the start.")
    w.heading(ws, f"B{CASH_ROW - 1}:{xl_col_to_name(5 + n)}{CASH_ROW - 1}", ["Month", "Month end", "Source", *CASH, "Bonds still owed", "Bonds still owed, trust's report"], (0, 1, 2), valign="bottom")
    ws.set_row(CASH_ROW - 2, 42)
    line = dict(bold=True, bg_color=WASH)
    r0, r1 = CASH_ROW, CASH_ROW + T - 1
    for j in range(5 + n):
        ws.write(CASH_ROW - 4, 1 + j, "Whole deal" if j == 0 else "", w.look(**line))
    for j, f in enumerate(CASH):
        c = xl_col_to_name(4 + j)
        if f not in ("Opening balance", "Closing balance"):
            w.put(ws, CASH_ROW - 4, 4 + j, f"=SUM({c}{r0}:{c}{r1})", w.look(num_format=MONEY, **line))
    link = w.look(num_format=MONEY, font_color=LINK)
    for t in range(T):
        r, s = r0 + t, ROW + t
        ws.write_number(r - 1, 1, t + 1, w.look(num_format="0", align="left"))
        w.put(ws, r - 1, 2, f"=EOMONTH({lookup('First month ends')},{t})", w.look(num_format=MONTH, align="left", font_color=LINK))
        w.put(ws, r - 1, 3, f'=IF(E{r}<=0,"",IF(B{r}<=Months_reported,"Reported",IF(B{r}<=Months_in_base,"Forecast","After")))', w.look())
        for j, f in enumerate(CASH):
            w.put(ws, r - 1, 4 + j, f"={e.picked(f, s)}", link)
        w.put(ws, r - 1, 4 + n, f"=MAX(0,Bonds_total-{e.picked('Principal paid, running total', s)})", link)
        w.put(ws, r - 1, 5 + n, f'=IF(B{r}>Months_reported,"",{reported_owed(f"B{r}")})', link)
    ws.freeze_panes(CASH_ROW - 1, 4), ws.repeat_rows(CASH_ROW - 2)


def reported_owed(month: str) -> str:
    """What the trust's report for a month says its bonds are owed."""
    cell = f"INDEX(Months[Bonds owed, reported],First_row+{month}-1)"
    return f'IF({cell}="","Not read",{cell})'


def scenario_sheet(w: Writer, ws, e: Engine) -> None:
    w.widths(ws, A=2, B=44, C_E=18, F=3, G=80)
    w.title(ws, "Scenarios", "=Deal_picked")
    w.words(ws, "B5", "Change the yellow cells. The base case is what the deal's filings show, so its settings stay as they are.")
    w.heading(ws, "B7:E7", ["Settings", *(s.name for s in M.SCENARIOS)])
    rows = [("Each month's loss rate, times the base case", [s.losses for s in M.SCENARIOS], TIMES, 50, "The deal's total comes to more or less than this, because the balance changes too."),
            ("Recoveries that do not come in", [s.haircut for s in M.SCENARIOS], "0%", 1, "For example because used cars sell for less."),
            ("Early payoffs, times the base case", [s.payoffs for s in M.SCENARIOS], TIMES, 10, "Fewer early payoffs leave more loans open, to pay interest and to default.")]
    for i, (label, values, shape, most, why) in enumerate(rows):
        ws.write(7 + i, 1, label, w.look())
        for k, v in enumerate(values):
            ws.write_number(7 + i, 2 + k, v, w.look(num_format=shape, font_color=TYPED, **({} if k == 0 else {"bg_color": SLIP, "border": 1, "border_color": AXIS})))
        ws.write(7 + i, 6, why, w.look(font_color=SECOND))
        ws.data_validation(7 + i, 3, 7 + i, 4, {"validate": "decimal", "criteria": "between", "minimum": 0, "maximum": most, "error_title": "Out of range", "error_message": f"Enter a number from 0 to {'100%' if most == 1 else most}."})
    w.heading(ws, "B12:E12", ["Over the life of the deal", *(s.name for s in M.SCENARIOS)])
    money, strong = w.look(num_format=MONEY), w.look(num_format=MONEY, bold=True)
    under = w.look(num_format=MONEY, bold=True, top=1, top_color=INK)
    total = lambda k, f: f"=SUM({e.cells(k, f)})"
    paid = lambda k: f"Engine!{e.block[k]['Principal paid, running total']}{e.last}"
    ratio = lambda k: f"=IF(Balance_at_cutoff>0,{'CDE'[k]}15/Balance_at_cutoff,0)"
    lines = [("Charged off", lambda k: total(k, "Charged off"), money), ("Recoveries", lambda k: total(k, "Recoveries"), money), ("Net loss", lambda k: f"={'CDE'[k]}13-{'CDE'[k]}14", under),
             ("Net loss, share of the balance at cutoff", ratio, w.look(num_format=SHARE2, bold=True)), ("Interest collected", lambda k: total(k, "Interest"), money), ("Servicing fee", lambda k: total(k, "Servicing fee"), money),
             ("Cash after the fee", lambda k: total(k, "Cash after the fee"), money), ("Paid to the bonds as interest", lambda k: total(k, "Bond interest"), money),
             ("Paid to the bonds as principal", lambda k: f"=MIN(Bonds_total,{paid(k)})", money), ("Left for the lender", lambda k: total(k, "Left for the lender"), under),
             ("Bonds never paid back", lambda k: f"=MAX(0,Bonds_total-{paid(k)})", strong), ("Months until the last loan is paid or bought", lambda k: f'=COUNTIF({e.cells(k, "Opening balance")},">0")', w.look(num_format="0")),
             ("Last loans, bought by the lender", lambda k: total(k, "Bought at the end"), money)]
    for i, (label, formula, look) in enumerate(lines):
        ws.write(12 + i, 1, label, w.look(bold=look in (under, strong) or "share" in label))
        for k in range(3):
            w.put(ws, 12 + i, 2 + k, formula(k), look)
    ws.conditional_format("C23:E23", {"type": "cell", "criteria": ">", "value": 0.5, "format": w.book.add_format({"font_color": RED})})
    w.put(ws, "B27", '=IF(Bonds_total>0,"What is left for the lender counts the last loans it bought, at their balance. The payment order is simplified, and the Bonds sheet says how.","This deal\'s bond classes are not on file, so the lines about bonds do not apply.")', w.look(font_color=SECOND))
    ws.write("B28", "Ford, BMW, Capital One, Fifth Third and Hyundai take all or part of the car's sale off before they charge a loan off. The recoveries setting doesn't touch that part.", w.look(font_color=SECOND))


FITS = 200                                       # characters of a note that fit on the Bonds sheet before the loss levels


def bond_notes(res: Results) -> list[str]:
    """What is simplified in the bond model and how much it moves the answer."""
    say = lambda key: res.text(f"excel.{key}")
    lines = ["Real deals let the lender take cash out once the cushion reaches a target, draw on the reserve account in any month that falls short, and change the order when losses run high."]
    if all(f"excel.owed.24.{k}.ahead" in res.entries for k in ("subprime", "prime")):
        lines.append(f"This model lets nothing out, so it pays bonds down faster. After 24 months it is {say('owed.24.subprime.ahead')} points of the balance ahead of the trust's report in the middle subprime deal and {say('owed.24.prime.ahead')} in the middle prime deal.")
    if "excel.cushion.middle" in res.entries:
        lines.append(f"With cash let out at each deal's own pace, the lowest class's break-even is {say('cushion.middle')} points lower in the middle deal and over {say('cushion.one_in_twenty')} points lower in one deal in twenty.")
    return lines + ["These describe the loans and the size of the classes. They are not a rating or a forecast of default. Classes the lender kept count as bonds, and a class with no rate earns no interest."]


def bond_sheet(w: Writer, ws, e: Engine, g: Grid, res: Results) -> None:
    w.widths(ws, A=2, B=12, C_D=17, E=19, F=16, G_I=16, J_K=14, L=3, M_P=15, Q=3, R=10, S_T=15)
    w.title(ws, "Bonds", PICKED)
    w.words(ws, "B5", "How much the pool can lose before each class stops getting all its principal back. Early payoffs and recoveries are the picked scenario's.")
    ws.write("B6", "Simplified: the fee first, then interest on every class, then principal from the top class down, and nothing to the lender until every class is paid.", w.look(bold=True, font_color=INK))
    w.heading(ws, "B8:K8", ["Class", "Sold for", "Rate", "This class and above", "Cushion below it", "Unpaid, base", "Unpaid, downside", "Unpaid, severe", "Break-even loss", "Times the base loss"], valign="bottom")
    ws.set_row(7, 30)
    first = 9
    w.heading(ws, "M8:P8", ["Losses tried, times the base", "Net loss", "Cash to principal", "Classes paid in full"], valign="bottom")
    w.heading(ws, f"M{SECOND_PASS[0] - 1}:P{SECOND_PASS[0] - 1}", f"{FINER} more, where the lowest class stops being paid")
    w.heading(ws, "R8:T8", ["Class", "Levels that pay it", f"Of the {FINER} finer ones"], valign="bottom")
    r0, r1 = FIRST_PASS
    for k in range(LEVELS + FINER):
        r = first + k if k < LEVELS else SECOND_PASS[0] + k - LEVELS
        for j, (cells, shape) in enumerate(((g.multiples, TIMES), (g.results, SHARE2), (g.paid, MONEY))):
            w.put(ws, r - 1, 12 + j, f"={cells.split(',')[k]}", w.look(num_format=shape, font_color=LINK))
        w.put(ws, r - 1, 15, f'=IF(Bonds_total>0,SUMPRODUCT((Bond_sold_for>0)*(Bond_through<=O{r}+0.5)),"")', w.look(num_format="0"))
    row_in, count = "MATCH(Deal_picked,Classes[Deal],0)", "COUNTIF(Classes[Deal],Deal_picked)"
    for i in range(SLOTS):
        r = first + i
        nth = f"ROWS(C${first}:C{r})"
        here = f"{nth}<={count}"
        w.put(ws, r - 1, 1, f'=IF({here},INDEX(Classes[Class],{row_in}+{nth}-1),"")', w.look(font_color=LINK))
        w.put(ws, r - 1, 2, f"=IF({here},INDEX(Classes[Sold for],{row_in}+{nth}-1),0)", w.look(num_format=UNLESS_NONE, font_color=LINK))
        w.put(ws, r - 1, 3, f'=IF({here},INDEX(Classes[Rate],{row_in}+{nth}-1),"")', w.look(num_format=SHARE2, font_color=LINK))
        w.put(ws, r - 1, 4, f"=IF({here},SUM(C${first}:C{r}),0)", w.look(num_format=UNLESS_NONE))
        w.put(ws, r - 1, 5, f'=IF({here},1-E{r}/Balance_at_cutoff,"")', w.look(num_format=SHARE))
        for k in range(3):
            w.put(ws, r - 1, 6 + k, f"=IF({here},MIN(C{r},MAX(0,E{r}-Engine!${e.block[k]['Principal paid, running total']}${e.last})),\"\")", w.look(num_format=MONEY, font_color=LINK))
        # Where the last loans stop paying off every bond, the lender stops buying them, the pool runs on, and the
        # loss jumps. The lowest class stops being paid right there, so it gets the last finer level that pays it.
        # A class above it lies on the straight line between its two levels.
        cash, loss, finer = f"$O${r0}:$O${r1}", f"$N${r0}:$N${r1}", f"$N${SECOND_PASS[0]}:$N${SECOND_PASS[1]}"
        k, n = f"S{r}", f"T{r}"
        w.put(ws, r - 1, 17, f"=B{r}", w.look())
        w.put(ws, r - 1, 18, f'=IF({here},{levels_paid(FIRST_PASS, f"E{r}", LEVELS)},"")', w.look(num_format="0")), w.put(ws, r - 1, 19, f'=IF({here},IF({k}=Lowest_pays,{levels_paid(SECOND_PASS, f"E{r}", FINER)},""),"")', w.look(num_format="0"))
        between = f"INDEX({loss},{k})+(INDEX({cash},{k})-E{r})/(INDEX({cash},{k})-INDEX({cash},{k}+1))*(INDEX({loss},{k}+1)-INDEX({loss},{k}))"
        w.put(ws, r - 1, 9, f'=IF(NOT({here}),"",IF({k}=0,"Not covered",IF({k}={LEVELS},"Over "&TEXT(N${r1},"0%"),IF({k}=Lowest_pays,IF({n}=0,INDEX({loss},{k}),INDEX({finer},{n})),{between}))))', w.look(num_format=SHARE, bold=True, align="right"))
        w.put(ws, r - 1, 10, f'=IF(ISNUMBER(J{r}),IF(Scenarios!$C$16>0,J{r}/Scenarios!$C$16,""),"")', w.look(num_format=TIMES))
    r = first + SLOTS
    line = dict(bold=True, top=1, top_color=INK)
    for j in range(1, 11):
        ws.write(r - 1, j, "All classes" if j == 1 else "", w.look(**line))
    for j in (2, 6, 7, 8):
        c = xl_col_to_name(j)
        w.put(ws, r - 1, j, f"=SUM({c}{first}:{c}{r - 1})", w.look(num_format=MONEY, **line))
    w.put(ws, r - 1, 5, '=IF(Bonds_total>0,1-Bonds_total/Balance_at_cutoff,"")', w.look(num_format=SHARE, **line))
    w.put(ws, r + 1, 1, '=IF(Bonds_total>0,"Behind the bonds sits a reserve account of "&TEXT(Reserve_account,"$#,##0")&". The model adds it in the month the pool runs out.","This deal\'s bond classes are not on file.")', w.look())
    given = lookup("Paid in by the lender")
    account = f"(SUMIFS(Months[Other cash paid in],Months[Deal],Deal_picked)-{given})"
    w.put(ws, r + 2, 1, f'=IF({given}>0,"The lender\'s affiliate has put "&TEXT({given},"$#,##0")&" into this trust, in cash or by giving up its fee. The model counts it, and without it these break-evens would be lower.",'
                        f'IF({account}>0.5,"A yield supplement account, cash set aside at the sale, adds "&TEXT({account},"$#,##0")&" over the deal\'s life.",""))', w.look())
    for i, line in enumerate(bond_notes(res)):
        ws.write(r + 3 + i, 1, line, w.look(font_color=SECOND))
    w.heading(ws, f"B{OWED_ROW}:F{OWED_ROW}", ["Month", "Owed, this model", "Owed, trust's report", "Model less report", "Share of balance"], valign="bottom")
    ws.set_row(OWED_ROW - 1, 30)
    ws.write(f"G{OWED_ROW}", "Bonds still owed in the base case, beside the deal's own monthly reports", w.look(font_color=SECOND, indent=1))
    for i in range(len(AGES) + 1):
        r = OWED_ROW + 1 + i
        w.put(ws, r - 1, 1, f"={AGES[0]}*ROWS(B${OWED_ROW + 1}:B{r})" if i < len(AGES) else "=Months_reported", w.look(num_format="0" if i < len(AGES) else '"Last, "0', align="left"))
        w.put(ws, r - 1, 2, f'=IF(B{r}>Months_reported,"",MAX(0,Bonds_total-INDEX({e.cells(0, "Principal paid, running total")},B{r})))', w.look(num_format=MONEY, font_color=LINK))
        w.put(ws, r - 1, 3, f'=IF(B{r}>Months_reported,"",{reported_owed(f"B{r}")})', w.look(num_format=MONEY, font_color=LINK, align="right"))
        w.put(ws, r - 1, 4, f'=IF(AND(ISNUMBER(C{r}),ISNUMBER(D{r})),C{r}-D{r},"")', w.look(num_format=MONEY)), w.put(ws, r - 1, 5, f'=IF(ISNUMBER(E{r}),E{r}/Balance_at_cutoff,"")', w.look(num_format=SHARE))


OWED_ROW = 26                                      # the heading over the balances in the trust's reports, on Bonds
CHART_ROW = 6                                      # the first month's row on Chart data


def chart_data(w: Writer, ws, e: Engine) -> None:
    """Lines for the charts. Past a line's last month its last point repeats, so nothing more is drawn and no
    cell has to hold an error."""
    w.widths(ws, A=2, B=10, C_N=14, O=3, P=12, Q_T=14)
    w.title(ws, "Chart data")
    w.words(ws, "B3", "What the charts draw. A line that ends early repeats its last point.")
    w.heading(ws, "B5:N5", ["Month", "Months since cutoff, reported", "Reported", "Months since cutoff, plan", "Lender's published curve", "Months since cutoff, picked", "Picked scenario", "Months since cutoff", "Base", "Downside", "Severe",
                            "Balance, base, $ millions", "Balance, picked, $ millions"], valign="bottom")
    w.heading(ws, "P5:T5", ["Class", "Break-even loss", "Base loss", "Downside loss", "Severe loss"], valign="bottom")
    for k, s in enumerate(M.SCENARIOS):                       # the lines lie close together on a prime deal, so the legend gives the numbers
        w.put(ws, 4, 17 + k, f'="{s.name} loss, "&TEXT(Scenarios!{"CDE"[k]}16,"0.0%")', w.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, text_wrap=True, align="right", valign="bottom"))
    ws.set_row(4, 42)
    count, since, link = w.look(num_format="0", align="left"), w.look(num_format="0"), w.look(num_format=SHARE2, font_color=LINK)
    plan = lambda column, months: f"INDEX('Plan vs actual'!${column}${PLAN_ROW + 1}:${column}${PLAN_ROW + T},MIN($B{{r}},{months}))/Balance_at_cutoff"
    lasts = "INDEX(Scenarios!$C$24:$E$24,Scenario_number)"
    for t in range(T):
        r, s = CHART_ROW + t, ROW + t
        put = lambda j, formula, look: w.put(ws, r - 1, j, "=" + formula.replace("{r}", str(r)), look)
        ws.write_number(r - 1, 1, t + 1, count)
        put(2, "MIN($B{r},Months_reported)-1+First_month_covers", since), put(3, plan("K", "Months_reported"), link)
        put(4, "IF(Plan_row=0,0,MIN($B{r},Months_in_base)-1+First_month_covers)", since), put(5, f"IF(Plan_row=0,0,{plan('J', 'Months_in_base')})", link)
        put(6, f"MIN($B{{r}},{lasts})-1+First_month_covers", since), put(7, ("" if t == 0 else f"H{r - 1}+") + f"{e.picked('Net loss', s)}/Balance_at_cutoff", link)
        put(8, "MIN($B{r},MAX(Scenarios!$C$24:$E$24))-1+First_month_covers", since)
        for k in range(3):
            put(9 + k, ("" if t == 0 else f"{xl_col_to_name(9 + k)}{r - 1}+") + f"Engine!{e.block[k]['Net loss']}{s}/Balance_at_cutoff", link)
        put(12, f"Engine!{e.block[0]['Closing balance']}{s}/1000000", w.look(num_format="#,##0.0", font_color=LINK)), put(13, f"{e.picked('Closing balance', s)}/1000000", w.look(num_format="#,##0.0", font_color=LINK))
    for i in range(SLOTS):
        r, b = CHART_ROW + i, 9 + i
        w.put(ws, r - 1, 15, f"=Bonds!B{b}", w.look(font_color=LINK))
        w.put(ws, r - 1, 16, f'=IF(ISNUMBER(Bonds!J{b}),Bonds!J{b},IF(LEFT(Bonds!J{b},4)="Over",Bonds!$N${8 + LEVELS},0))', link)
        for k in range(3):
            w.put(ws, r - 1, 17 + k, f"=Scenarios!${'CDE'[k]}$16", link)
    ws.freeze_panes(CHART_ROW - 1, 2)


def deal_sheet(w: Writer, ws, e: Engine) -> None:
    w.widths(ws, A=2, B=30, C=34, D=3, E=44, F_G=20)
    w.title(ws, "Deal", "Pick a deal and a scenario in the yellow cells. Every sheet follows.")
    pick = w.look(font_color=TYPED, bg_color=SLIP, border=1, border_color=INK, bold=True, font_size=12)
    name = w.look(bold=True, font_size=12, font_color=INK)
    ws.set_row(4, 22), ws.set_row(5, 22)
    ws.write("B5", "Deal", name), ws.write("B6", "Scenario", name), ws.write("C5", w.first, pick), ws.write("C6", "Base", pick)
    ws.data_validation("C5", {"validate": "list", "source": "=Deal_list", "input_title": "Pick a deal", "input_message": f"Use the arrow, or type a name such as {w.first}.", "error_title": "Not on the list", "error_message": "Pick a deal from the list. The Deals sheet has them all."})
    ws.data_validation("C6", {"validate": "list", "source": "=Scenario_names", "error_title": "Not on the list", "error_message": "Pick Base, Downside or Severe."})
    ws.write("E5", "Checks", name), w.put(ws, "F5", "=Checks_result", w.look(bold=True, font_color=LINK))
    status(w, ws, "F5")
    w.put(ws, "E6", '=IF(Months_in_base>Months_reported,"The last "&IF(Months_in_base-Months_reported=1,"month of the base case is",(Months_in_base-Months_reported)&" months of the base case are")&" this project\'s forecast.","The base case is what happened. The deal has ended.")', w.look(font_color=SECOND))
    given = lookup("Paid in by the lender")
    w.put(ws, "E7", f'=IF({given}>0,"The lender\'s affiliate has put "&TEXT({given},"$#,##0")&" into this trust, in cash or by giving up its fee.","")', w.look(font_color=SECOND))
    w.heading(ws, "B8:C8", "The pool")
    facts = [("Lender", lookup("Lender"), None), ("Kind of pool", lookup("Kind of pool"), None), ("Sold", lookup("Sold"), DAY), ("Loans", lookup("Loans"), WHOLE), ("Balance at cutoff", "Balance_at_cutoff", MONEY), ("Average interest rate", lookup("Average rate"), SHARE2),
             ("Average credit score", lookup("Average score"), "0"), ("Share on used cars", lookup("Used cars"), "0%"), ("Servicing fee, a year", "Fee_a_year", SHARE2), ("Status", lookup("Status"), None),
             ("Last month reported", f"EOMONTH({lookup('First month ends')},Months_reported-1)", MONTH), ("Balance left then", lookup("Balance left"), SHARE)]
    for i, (label, formula, shape) in enumerate(facts):
        ws.write(8 + i, 1, label, w.look()), w.put(ws, 8 + i, 2, f"={formula}", w.look(font_color=LINK, align="left", **({"num_format": shape} if shape else {})))
    w.heading(ws, "E8:G8", "Losses so far")
    link, share = w.look(num_format=MONEY, font_color=LINK), w.look(num_format=SHARE2, align="right")
    lines = [("Net loss", "='Plan vs actual'!K12", link), ("Share of the balance at cutoff", "=IF(Balance_at_cutoff>0,F9/Balance_at_cutoff,0)", w.look(num_format=SHARE2, bold=True)),
             ("What the lender published for this point", "=IF(Plan_row=0,\"None published\",'Plan vs actual'!J12/Balance_at_cutoff)", share), ("What it published for the life of the deal", f'=IF(Plan_row=0,"None published",{lookup("Published loss")})', w.look(num_format=SHARE2, align="right", font_color=LINK))]
    for i, (label, formula, look) in enumerate(lines):
        ws.write(8 + i, 4, label, w.look(bold=i == 1)), w.put(ws, 8 + i, 5, formula, look)
    w.heading(ws, "E14:E14", "Over the life of the deal")
    head = w.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, align="right")
    w.put(ws, "F14", "=Scenario_picked", head), ws.write("G14", "Base", head)
    lines = [("Net loss", 15, MONEY), ("Share of the balance at cutoff", 16, SHARE2), ("Interest collected", 17, MONEY), ("Left for the lender after the bonds", 22, MONEY), ("Bonds never paid back", 23, MONEY), ("Months until the last loan is paid or bought", 24, "0")]
    for i, (label, row, shape) in enumerate(lines):
        ws.write(14 + i, 4, label, w.look(bold=i == 1))
        for c, source in (("F", f"INDEX(Scenarios!C{row}:E{row},Scenario_number)"), ("G", f"Scenarios!C{row}")):
            w.put(ws, f"{c}{15 + i}", f'=IF(Bonds_total=0,"Not on file",{source})' if row in (22, 23) else f"={source}", w.look(num_format=shape, font_color=LINK, align="right", bold=i == 1))


def status(w: Writer, ws, cells: str) -> None:
    ws.conditional_format(cells, {"type": "text", "criteria": "begins with", "value": "Pass", "format": w.book.add_format({"font_color": "#1B6E3C", "bg_color": "#E6F4EA"})})
    ws.conditional_format(cells, {"type": "text", "criteria": "begins with", "value": "Fail", "format": w.book.add_format({"font_color": RED, "bg_color": "#FBE9E5"})})


def lender_sheet(w: Writer, ws, book: Book) -> None:
    """The PivotTable is put here by exceltools.finish. A file written without Excel says so."""
    w.widths(ws, A=2, B=24, C_G=18, H=3)
    w.title(ws, "Lenders", "A PivotTable over the Deals sheet. Use the buttons beside it to pick kinds of pool, years and deals old enough to judge.")
    w.words(ws, "B4", "Net loss is what has been lost so far, so a lender with many young deals looks better than it will end up. For a fair comparison, press Yes under Old enough to judge.")


CHECK_HEAD = ["This workbook", "Compared with", "Difference", "Result", "What is compared"]


def checks_sheet(w: Writer, ws, book: Book, e: Engine, g: Grid) -> None:
    w.widths(ws, A=2, B=52, C_E=22, F=18, G=96)
    w.title(ws, "Checks", "Every total against RESULTS.md, the project's list of published numbers, and against the same model written in Python.")
    row = 6
    known = lambda key: f'_xlfn.XLOOKUP({key},Results[Name],Results[Value],"")'
    cents, counts = '#,##0.00;(#,##0.00);"-"', WHOLE

    def block(words: str) -> None:
        nonlocal row
        row += 1
        w.heading(ws, f"B{row}:G{row}", [words, *CHECK_HEAD], (0, 5)), ws.write(row - 1, 5, "Result", w.look(bold=True, font_color=INK, bg_color=WASH, bottom=1, bottom_color=INK, align="center"))
        row += 1

    def check(label: str, ours: str, theirs: str, what: str, within: float = 0.5, shape: str = cents, unless: tuple[str, str] | None = None) -> None:
        """One line. `unless` is a condition under which it does not apply, and what it says then."""
        nonlocal row
        ws.write(row - 1, 1, label, w.look())
        w.put(ws, row - 1, 2, f"={ours}", w.look(num_format=shape)), w.put(ws, row - 1, 3, f"={theirs}", w.look(num_format=shape, font_color=LINK))
        both = f"AND(ISNUMBER(C{row}),ISNUMBER(D{row}))"
        w.put(ws, row - 1, 4, f'=IF({both},ROUND(C{row}-D{row},4),"")', w.look(num_format=shape))
        test = f'IF({both},IF(ABS(C{row}-D{row})<={within},"Pass","Fail"),"Fail")'
        w.put(ws, row - 1, 5, f'=IF({unless[0]},"{unless[1]}",{test})' if unless else f"={test}", w.look(bold=True, align="center"))
        ws.write(row - 1, 6, what, w.look(font_color=SECOND))
        row += 1

    paid = lambda k: f"Engine!{e.block[k]['Principal paid, running total']}{e.last}"
    pick = lambda parts: "CHOOSE(Scenario_number," + ",".join(parts) + ")"
    no_bonds, no_plan = ("Bonds_total=0", "No bonds on file"), ("Plan_row=0", "None published")
    block("The deal you picked")
    key = lookup("Key")
    entry = lambda what: known(f'"deal."&{key}&".{what}"')
    check("Loans", lookup("Loans"), entry("loans"), "The Deals sheet against RESULTS.md", shape=counts)
    check("Balance at cutoff", "Balance_at_cutoff", entry("pool"), "The Engine against RESULTS.md")
    check("Net loss so far", "'Plan vs actual'!F12", entry("net_loss"), "Its months added up on Plan vs actual, against RESULTS.md")
    check("Published loss at the end of the curve, percent", f"IF(Plan_row=0,0,100*INDEX(Plans[M{T}],Plan_row))", f'IF(Plan_row=0,0,100*IF({entry("published_to_call")}="",{entry("published_life")},IF(ABS(C{row}/100-{entry("published_to_call")})<ABS(C{row}/100-{entry("published_life")}),{entry("published_to_call")},{entry("published_life")})))',
          "The Plans sheet against RESULTS.md. Some lenders' curves run to the last loan and some to the expected early payoff of the bonds", 0.006, unless=no_plan)
    check("Base case, balance at the end", f"INDEX({e.cells(0, 'Closing balance')},Months_in_base)+INDEX({e.cells(0, 'Bought at the end')},Months_in_base)", "INDEX(Months[Closing],First_row+Months_in_base-1)", "The Engine rebuilds the balance from monthly rates, and has to land on the Months sheet's")
    check("Base case, net loss", "Scenarios!C15", "SUMIFS(Months[Charged off],Months[Deal],Deal_picked)-SUMIFS(Months[Recoveries],Months[Deal],Deal_picked)", "The Engine against the Months sheet")
    ended = f'{lookup("Status")}="Ended"'
    check("Base case, bonds left unpaid by a deal that has ended", "Scenarios!C23", "0", "A deal doesn't end before its bonds are paid, so the base case has to pay them too", unless=(f"NOT(AND(Bonds_total>0,{ended}))", "Still reporting"))
    for k, s in enumerate(M.SCENARIOS):
        check(f"{s.name}, every dollar of the balance accounted for", "+".join(f"SUM({e.cells(k, f)})" for f in ("Regular principal", "Paid off early", "Charged off", "Other changes", "Bought at the end")), "Opening_balance",
              "Principal, charge-offs, other changes and the last purchase, against the opening balance")
    for k, s in enumerate(M.SCENARIOS):
        check(f"{s.name}, every dollar of cash paid out", f"SUM({e.cells(k, 'Bond interest')})+{paid(k)}", f"SUM({e.cells(k, 'Cash after the fee')})+SUM({e.cells(k, 'From the reserve account')})",
              "What the bonds and the lender got, against cash collected plus the reserve account", unless=no_bonds)
    check("Break-even sheet, cash to principal", g.extra_paid, pick([paid(k) for k in range(3)]), "The Break-even sheet runs the picked scenario with shorter formulas, and has to agree with the Engine", 1.0)
    check("Break-even sheet, net loss", f"{g.extra_loss}*Balance_at_cutoff", "INDEX(Scenarios!C15:E15,Scenario_number)", "The same for the net loss", 1.0)

    block("The same model in Python")
    settings = [(name, k, value) for k, s in enumerate(M.SCENARIOS) for name, value in (("Loss_multiple", s.losses), ("Recovery_haircut", s.haircut), ("Payoff_speed", s.payoffs))]
    changed = ("OR(" + ",".join(f"INDEX({name},{k + 1})<>{value}" for name, k, value in settings) + ")", "Settings changed")
    twin = lambda column: f"_xlfn.XLOOKUP(Deal_picked,Twin[Deal],Twin[{column}])"
    for k, s in enumerate(M.SCENARIOS):
        c = "CDE"[k]
        check(f"{s.name}, net loss", f"Scenarios!{c}15", twin(f"{s.name} net loss"), "The Scenarios sheet against the Python version, to the dollar", unless=changed)
        check(f"{s.name}, interest", f"Scenarios!{c}17", twin(f"{s.name} interest"), "The Scenarios sheet against the Python version, to the dollar", unless=changed)
        check(f"{s.name}, left for the lender", f"IF(Bonds_total=0,0,Scenarios!{c}22)", twin(f"{s.name} left for the lender"), "The Scenarios sheet against the Python version, to the dollar", unless=changed)
    low = f"INDEX(Bonds!$J$9:$J${8 + SLOTS},MAX(1,COUNTIF(Classes[Deal],Deal_picked)))"
    check("Lowest class, break-even loss, percent", f"IF(ISNUMBER({low}),100*{low},0)", "100*" + pick([twin(f"{s.name} break-even") for s in M.SCENARIOS]), "The Bonds sheet against the Python version", 0.001, unless=changed)

    block("All deals")
    reported = 'SUMIFS(Months[{0}],Months[Source],"Reported")'
    check("Deals", "ROWS(Deals[Deal])", known('"excel.deals"'), "Rows on the Deals sheet against RESULTS.md", shape=counts)
    check("Loans", "SUM(Deals[Loans])", known('"excel.loans"'), "The Deals sheet against RESULTS.md", shape=counts)
    check("Balance at cutoff", "SUM(Deals[Balance])", known('"excel.pool"'), "The Deals sheet against RESULTS.md")
    check("Net loss so far", f"{reported.format('Charged off')}-{reported.format('Recoveries')}", known('"excel.net_loss"'), "Every reported month added up, against RESULTS.md")
    check("Other cash paid in", reported.format("Other cash paid in"), known('"excel.paid_in.all"'), "Every reported month added up, against RESULTS.md")
    check("Paid in by a lender's affiliate", "SUM(Deals[Paid in by the lender])", known('"excel.paid_in.lender"'), "The Deals sheet against RESULTS.md")
    check("Deal-months", "ROWS(Months[Deal])", known('"excel.months"'), "Rows on the Months sheet against RESULTS.md", shape=counts)
    check("Deals with a published curve", "SUMPRODUCT(--(COUNTIF(Deals[Deal],Plans[Deal])>0))", known('"excel.with_plan"'), "The Plans sheet against RESULTS.md", shape=counts)
    check("Deals with bond classes", "SUMPRODUCT(--(Deals[Bond classes]>0))", known('"excel.with_bonds"'), "The Bond classes sheet against RESULTS.md", shape=counts)
    check("Deals whose months do not add up to their net loss", "SUMPRODUCT(--(ABS(Deals[Net loss from months]-Deals[Net loss])>0.5))", "0", "Each deal's reported months against the net loss on its last report", shape=counts)
    check("Months whose flows do not add up", "SUMPRODUCT(--(ABS(Months[Opening]-Months[Regular principal]-Months[Paid off early]-Months[Charged off]-Months[Other changes]-Months[Closing])>0.02))", "0", "The opening balance less all that left it, against the closing balance", shape=counts)
    slicer = (f"ABS({w.pivot('Deals')}-ROWS(Deals[Deal]))>0.5", "Buttons pressed")
    check("PivotTable, balance of every lender", w.pivot("Balance at cutoff"), "SUM(Deals[Balance])", "The PivotTable's grand total against the Deals sheet, when no button on it is pressed", unless=slicer)
    check("PivotTable, net loss of every lender", w.pivot("Net loss so far"), "SUM(Deals[Net loss])", "The same for the net loss", unless=slicer)
    last = lambda column: xl_col_to_name(column)
    grid, blocks = last(2 + len(HELP) + 2 * (LEVELS + FINER + 1)), last(2 + 2 * len(RATES) + 3 * (len(FLOWS) + 1))
    calculated = (f"Engine!$C$4:${blocks}${ROW + T - 1}", f"'Break-even'!$C$5:${grid}${GRID_ROW + T - 1}", f"'Plan vs actual'!$B$8:$N${PLAN_ROW + T}", f"'Cash flow'!$B$8:${last(5 + len(CASH))}${CASH_ROW + T - 1}",
                  "Scenarios!$B$7:$E$27", "Deal!$B$6:$G$20", f"Bonds!$B$9:$T${SECOND_PASS[1]}", f"'Chart data'!$B${CHART_ROW}:$T${CHART_ROW + T - 1}")
    errors = "+".join(f"SUMPRODUCT(--ISERROR({cells}))" for cells in calculated)
    check("Cells with an error", errors, "0", "On every sheet that calculates", shape=counts)

    block("By lender")
    for lender in sorted(book.deals.Lender.unique()):
        quoted, short = lender.replace('"', '""'), slug(lender)
        for words, column, what, shape in (("balance", "Balance", "pool", cents), ("loans", "Loans", "loans", counts), ("net loss", "Net loss", "net_loss", cents)):
            check(f"{lender}, {words}", f'SUMIFS(Deals[{column}],Deals[Lender],"{quoted}")', known(f'"excel.lender.{short}.{what}"'), "The Deals sheet against RESULTS.md", shape=shape)
    cells = f"F8:F{row - 1}"
    ws.write("B5", "Overall", w.look(bold=True, font_size=12, font_color=INK))
    w.put(ws, "C5", f'=IF(COUNTIF({cells},"Fail")=0,"Pass: all "&COUNTIF({cells},"Pass")&" checks","Fail: "&COUNTIF({cells},"Fail")&" of "&(COUNTIF({cells},"Fail")+COUNTIF({cells},"Pass"))&" checks")', w.look(bold=True, font_size=12))
    w.words(ws, "E5", "A line that says anything but pass or fail does not apply to what is picked now.")
    status(w, ws, cells), status(w, ws, "C5")
    ws.freeze_panes(5, 2)


def notes_sheet(w: Writer, ws, book: Book, res: Results, made: dt.date) -> None:
    w.widths(ws, A=2, B=30, C=120)
    w.title(ws, "Notes", "Where the numbers come from, and what is simplified")
    n = {k: res.text(f"excel.{k}") for k in ("deals", "with_bonds", "with_plan", "lenders_with_bonds", "without_scores", "paid_in.account", "paid_in.account_deals", "paid_in.lender_cash", "paid_in.lender_cash_deals", "paid_in.lender_fees",
                                             "paid_in.lender_fees_deals", "exact.deals", "exact.compared", "exact.close", "exact.worst")}
    without = sorted(set(book.deals.Deal) - set(book.bonds))
    lines = [
        ("Sources", "Public filings on SEC.gov: the monthly loan files (Form ABS-EE), the monthly deal reports (Form 10-D) and the prospectuses (Form 424B). The sheets hold sums over whole pools and no single loans."),
        ("Which deals", f"{n['deals']} registered U.S. car loan deals whose loan files match their own monthly reports. Leases and motorcycles are left out"
         + (f", and so are {n['without_scores']} deals whose loans come without credit scores." if n["without_scores"] != "0" else ".")),
        ("Charge-offs and recoveries", "Charge-offs are the ones in the deal's monthly report. Recoveries are those less the change in the report's running total of net losses, so the months add up to the published figure. The record ends with the last report. In Santander Drive and Drive deals they include what Santander paid for loans it had already charged off."),
        ("Principal and interest", "Added up from the loan files. Paid off early is principal from loans that reached a zero balance that month without a loss, plus loans the lender bought back. Other changes is whatever else moved the balance."),
        ("Other cash paid in", f"Cash that reached a trust from outside its loans, in the month it came. Honda's deals hold a yield supplement account, cash set aside at the sale because many of their loans carry a rate too low to pay the bonds' interest and the fee: {n['paid_in.account']} so far in {n['paid_in.account_deals']} deals. Exeter's affiliate, EFCAR, LLC, put {n['paid_in.lender_cash']} of cash into {n['paid_in.lender_cash_deals']} deals sold in 2022 and gave up {n['paid_in.lender_fees']} of servicing fees on {n['paid_in.lender_fees_deals']}, as notes in their monthly reports say. In a scenario both keep their share of the balance."),
        ("Forecast months", "For a deal still reporting, the months ahead are this project's forecast. Losses follow the method on the site's Open deals page. The pool shrinks the way the lender's earlier deals did at the same age."),
        ("The end of a deal", "Lenders buy the last loans once little is left. The model does that in the first month, at or after the end of the base case, when the balance is no higher than where the real deal ended and that pays every class in full. Otherwise the pool runs on. For a deal still reporting it uses the middle of the lender's earlier deals. Losses stop there, so the loss over the life of an open deal is a little lower here than the site's forecast, which follows the pool to its last loan."),
        ("What a scenario does", "It multiplies every month's losses, takes a share off recoveries, and speeds up or slows down early payoffs, from the first month on. Interest and regular principal keep their share of the balance. A pool that outlasts the base case goes on at the average rates of its last six months."),
        ("Bonds", f"{n['with_bonds']} deals from {n['lenders_with_bonds']} lender programs have their classes on file, with balances, rates and the reserve account from each deal's first monthly report. " + (f"Without them: {', '.join(without)}." if without else "That is every deal here.")),
        ("Payment order", "Simplified. The fee, then interest on every class, then principal from the top class down, with nothing to the lender until every class is paid, and the reserve account added in the month the pool runs out. Real deals have targets, triggers and other uses of the reserve account. A floating class uses the rate of the fixed class sold beside it."),
        ("Break-even loss", f"The model runs the pool at {LEVELS} levels of loss, then at {FINER} more between the two where the lowest class stops being paid. That class gets the last level that still pays it, and the others are read between the two levels on either side of them. For {n['exact.deals']} deals I also searched for the exact answer: {n['exact.close']} of {n['exact.compared']} break-evens were within a quarter of a point of the balance, and the farthest was {n['exact.worst']} points off."),
        ("Published loss curves", f"{n['with_plan']} deals have one. A lender publishes it only when it keeps the bottom slice of the deal under the risk retention rule. It is an accounting assumption and not a promise."),
        ("Not included", "Taxes, trustee fees, late fees and swaps."),
        ("Data through", f"{made:%B} {made.day}, {made.year}. Built by src/alf/excel.py in the project's repository, where src/alf/dealmodel.py is the same model in Python."),
    ]
    for i, (label, words) in enumerate(lines):
        ws.write(4 + i, 1, label, w.look(bold=True, valign="top", font_color=INK)), ws.write(4 + i, 2, words, w.look(text_wrap=True, valign="top"))
        ws.set_row(4 + i, 14 * (1 + len(words) // 122) + 8)


def start_sheet(w: Writer, ws, book: Book, res: Results, made: dt.date) -> None:
    w.widths(ws, A=2, B=22, C=112)
    d = book.deals
    w.title(ws, "Auto loan deal model", f"{res.text('excel.deals')} car loan deals sold from {min(d.Sold).year} to {max(d.Sold).year}, holding {res.text('excel.pool')} of loans, from public SEC filings. Pick one and the whole workbook follows.", 22)
    w.heading(ws, "B5:C5", "How to use it")
    for i, words in enumerate(("Go to the Deal sheet and pick a deal in the yellow cell.", "Pick a scenario below it. Base is what the reports show, plus this project's forecast for months still ahead. Downside and severe lose more.",
                               "Change the yellow cells on Scenarios to try your own numbers. Nothing is locked, so if you type over a formula, download the file again.")):
        ws.write(5 + i, 1, f"Step {i + 1}", w.look(bold=True, font_color=INK)), ws.write(5 + i, 2, words, w.look())
    w.heading(ws, "B10:C10", "What is where")
    where = {"Deal": "The picker, the deal's facts, its losses and its balance", "Plan vs actual": "Losses each month against the curve the lender published, in dollars and percent, with flags", "Cash flow": "Money in and out of the pool by month, and what is left over",
             "Scenarios": "The settings, and the three scenarios side by side", "Bonds": "Each bond class, and the loss at which it stops being paid in full", "Lenders": "A PivotTable of every lender, with buttons to filter it",
             "Checks": "Every total against the project's published numbers, shown as pass or fail", "Notes": "Where the numbers come from, and what is simplified"}
    for i, name in enumerate(FRONT[1:]):
        ws.write_url(10 + i, 1, f"internal:'{name}'!A1", w.look(font_color=BLUE, underline=1), name), ws.write(10 + i, 2, where[name], w.look())
    w.words(ws, "C19", "The blue tabs hold the working and the gray tabs hold the data.")
    w.heading(ws, "B21:C21", "Colors")
    for i, (props, words) in enumerate((({"font_color": TYPED}, "A number from a filing, or typed in"), ({}, "A calculation"), ({"font_color": LINK}, "A link to another sheet"), ({"font_color": TYPED, "bg_color": SLIP, "border": 1, "border_color": AXIS}, "A cell for you to change"))):
        ws.write_number(21 + i, 1, 1234, w.look(num_format="#,##0", align="center", **props)), ws.write(21 + i, 2, words, w.look())
    ws.write("B27", "Checks", w.look(bold=True, font_size=12, font_color=INK)), w.put(ws, "C27", "=Checks_result", w.look(bold=True, font_size=12, font_color=LINK, align="left"))
    status(w, ws, "C27")
    ws.write("B29", "Data through", w.look(bold=True, font_color=INK)), ws.write("C29", f"{made:%B} {made.day}, {made.year}", w.look())
    ws.write("B30", "More", w.look(bold=True, font_color=INK)), ws.write_url("C30", SITE, w.look(font_color=BLUE, underline=1), "The website, with the study behind these numbers")


# ---------------------------------------------------------------------------------------------- charts
def charts(w: Writer, sheets: dict) -> None:
    font = {"name": "Arial", "size": 9, "color": SECOND}
    cells = lambda column, rows: f"='Chart data'!${column}${CHART_ROW}:${column}${CHART_ROW + rows - 1}"
    share, since = "Share of the balance at cutoff", "Months since cutoff"

    def dress(chart, title: str, x: str, y: str, shape: str, width: int, height: int, **axis):
        chart.set_title({"name": title, "name_font": {"name": "Arial", "size": 11, "bold": True, "color": INK}})
        chart.set_x_axis({"name": x, "name_font": {**font, "bold": False}, "num_font": font, "line": {"color": AXIS}, "major_gridlines": {"visible": False}, **axis})
        chart.set_y_axis({"name": y, "name_font": {**font, "bold": False}, "num_font": font, "min": 0, "num_format": shape, "line": {"none": True}, "major_gridlines": {"visible": True, "line": {"color": "#E4E8EF", "width": 0.75}}})
        chart.set_legend({"position": "bottom", "font": {**font, "color": INK}})
        chart.set_chartarea({"border": {"color": RULE}, "fill": {"color": "#FFFFFF"}})
        chart.set_size({"width": width, "height": height})
        return chart

    def lines(series: list[tuple[str, str, str, str]], *looks):
        chart = w.book.add_chart({"type": "scatter", "subtype": "straight"})
        for name, xs, ys, color in series:
            chart.add_series({"name": name, "categories": cells(xs, T), "values": cells(ys, T), "line": {"color": color, "width": 2.25}, "marker": {"type": "none"}})
        return dress(chart, *looks, min=0, major_unit=12)

    told, plan = ("Reported", "C", "D", RED), ("Lender's published curve", "E", "F", GOLD)
    put = lambda sheet, cell, chart, alt: sheets[sheet].insert_chart(cell, chart, {"description": alt, "object_position": 2})
    put("Deal", "B23", lines([("Picked scenario", "G", "H", BLUE), told, plan], "Cumulative net loss", since, share, "0.00%", 458, 330), "Cumulative net loss by month: the picked scenario, what was reported, and the curve the lender published")
    put("Deal", "E23", lines([("Base", "I", "M", AXIS), ("Picked scenario", "I", "N", BLUE)], "Balance still owed on the loans", since, "Millions of dollars", "$#,##0", 603, 330), "The pool's balance by month in the base case and the picked scenario")
    put("Plan vs actual", "P10", lines([told, plan], "Losses against the plan", since, share, "0.00%", 560, 340), "Cumulative net loss by month against the curve the lender published")
    put("Scenarios", "B30", lines([("Base", "I", "J", AXIS), ("Downside", "I", "K", BLUE), ("Severe", "I", "L", RED)], "Cumulative net loss", since, share, "0.00%", 700, 330), "Cumulative net loss by month in each of the three scenarios")
    bars = w.book.add_chart({"type": "column"})
    bars.add_series({"name": "Break-even loss", "categories": cells("P", SLOTS), "values": cells("Q", SLOTS), "fill": {"color": BLUE}, "gap": 80})
    levels = w.book.add_chart({"type": "line"})
    for column, color in (("R", AXIS), ("S", SECOND), ("T", RED)):
        levels.add_series({"name": f"='Chart data'!${column}$5", "categories": cells("P", SLOTS), "values": cells(column, SLOTS), "line": {"color": color, "width": 2.25}, "marker": {"type": "none"}})
    bars.combine(levels)
    put("Bonds", "B33", dress(bars, "What each class can take, against each scenario's loss", "Bond class, from the first paid to the last", share, "0%", 1010, 330), "Break-even loss of each bond class, with the net loss in each scenario as lines")
