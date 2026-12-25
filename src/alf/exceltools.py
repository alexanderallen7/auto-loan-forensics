"""What desktop Excel does for the workbook: the PivotTable and its slicers, a full recalculation, and the
proof that its formulas give the Python version's answer for every deal and scenario. Windows only.

Excel runs as its own hidden copy, so a workbook someone has open is never touched.
"""
from __future__ import annotations

import contextlib
import re
import shutil
import time
import zipfile
from pathlib import Path

import numpy as np
from xlsxwriter.utility import xl_cell_to_rowcol, xl_range

from . import dealmodel as M
from . import excel as X

DATABASE, ROWS, COUNT, SUM, TABULAR, DESCENDING, AUTOMATIC, BOTTOM, RIGHT = 1, 1, -4112, -4157, 1, 2, -4105, -4107, -4152
FIELDS = [("Deal", "Deals", COUNT, "#,##0"), ("Loans", "Number of loans", SUM, "#,##0"), ("Balance", "Balance at cutoff", SUM, "$#,##0"), ("Net loss", "Net loss so far", SUM, "$#,##0")]
SHARE = ("Lost so far", "Net loss, share of the balance", "0.00%")
BUTTONS = [("Old enough to judge", 2, 1), ("Kind of pool", 3, 1), ("Status", 2, 1), ("Year sold", 3, 4)]          # buttons in a row, rows of them
ERRORS = {-2146826281: "#DIV/0!", -2146826246: "#N/A", -2146826259: "#NAME?", -2146826288: "#NULL!", -2146826252: "#NUM!", -2146826265: "#REF!", -2146826273: "#VALUE!"}


BUSY = {-2147418111, -2147417846, -2147352573, -2146827284}      # what comes back when Excel turns a call away because it is busy


def again(what, tries: int = 40):
    """Do something in Excel, and start it over a moment later when Excel was busy."""
    import pywintypes
    for left in range(tries - 1, -1, -1):
        try:
            return what()
        except pywintypes.com_error as e:
            if e.hresult not in BUSY or not left:
                raise
            time.sleep(1)


@contextlib.contextmanager
def excel():
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    app = win32com.client.DispatchEx("Excel.Application")
    app.Visible, app.DisplayAlerts, app.ScreenUpdating = False, False, False
    try:
        yield app
    finally:
        again(lambda: [app.Workbooks(1).Close(False) for _ in range(app.Workbooks.Count)])
        again(app.Quit)
        del app
        pythoncom.CoUninitialize()


def summary(wb) -> None:
    """The lender summary: a PivotTable over the Deals sheet, and four sets of buttons."""
    ws = wb.Worksheets("Lenders")
    table = wb.PivotCaches().Create(DATABASE, "Deals").CreatePivotTable(ws.Range(X.PIVOT_AT), "Lender_summary")
    table.HasAutoFormat = False
    table.RowAxisLayout(TABULAR)
    table.PivotFields("Lender").Orientation = ROWS
    for source, caption, how, shape in FIELDS:
        table.AddDataField(table.PivotFields(source), caption, how).NumberFormat = shape
    table.CalculatedFields().Add(SHARE[0], "='Net loss'/Balance", True)
    table.AddDataField(table.PivotFields(SHARE[0]), SHARE[1], SUM).NumberFormat = SHARE[2]
    table.PivotFields("Lender").AutoSort(DESCENDING, "Balance at cutoff")
    table.TableStyle2 = "PivotStyleLight1"
    (row, column), last = xl_cell_to_rowcol(X.PIVOT_AT), len(FIELDS) + 1
    ws.Range(xl_range(row, column, row, column + last)).VerticalAlignment = BOTTOM
    heads = ws.Range(xl_range(row, column + 1, row, column + last))
    heads.WrapText, heads.HorizontalAlignment = True, RIGHT
    ws.Rows(ws.Range(X.PIVOT_AT).Row).RowHeight = 30
    left, top = ws.Range("I7").Left, ws.Range("I7").Top
    for field, across, down in BUTTONS:
        slicer = wb.SlicerCaches.Add2(table, field).Slicers.Add(ws)
        slicer.Caption, slicer.Style, slicer.NumberOfColumns, slicer.RowHeight = field, "SlicerStyleLight1", across, 18
        slicer.Left, slicer.Top, slicer.Width, slicer.Height = left, top, 260, 31 + 21 * down
        top += slicer.Height + 8


def stray(wb) -> list[str]:
    """Formulas Excel shows with an @, its mark for "one cell only", because they came from an older file format."""
    found = []
    for ws in wb.Worksheets:
        if ws.Name in X.STORED:
            continue
        cells = ws.UsedRange
        for i, row in enumerate(cells.Formula2):
            for j, f in enumerate(row):
                if isinstance(f, str) and f.startswith("=") and "@" in re.sub(r"\[[^\]]*\]", "", f):
                    found.append(f"{ws.Name}!{cells.Cells(i + 1, j + 1).Address.replace('$', '')} {f}")
    return found


def errors(wb) -> list[str]:
    """Every cell that shows an error."""
    found = []
    for ws in wb.Worksheets:
        cells = ws.UsedRange
        values = cells.Value2
        for i, row in enumerate(values if isinstance(values, tuple) else ((values,),)):
            for j, v in enumerate(row):
                if isinstance(v, int) and v in ERRORS:
                    found.append(f"{ws.Name}!{cells.Cells(i + 1, j + 1).Address.replace('$', '')} {ERRORS[v]}")
    return found


def finish(path: Path) -> dict:
    """Add the PivotTable, recalculate everything, save, and take out what Excel says about this computer."""
    path = Path(path).resolve()
    out = again(lambda: _finish(path), 5)                    # nothing is saved until the end, so it can start over
    clean(path)
    return out


def _finish(path: Path) -> dict:
    with excel() as app:
        wb = app.Workbooks.Open(str(path))
        app.Calculation = AUTOMATIC
        summary(wb)
        odd = stray(wb)
        app.CalculateFullRebuild()
        bad = errors(wb)
        verdict = wb.Worksheets("Checks").Range("C5").Value
        for ws in list(wb.Worksheets)[::-1]:
            ws.Activate()
            app.ActiveWindow.ScrollRow = app.ActiveWindow.ScrollColumn = 1
            ws.Range("C5" if ws.Name == "Deal" else "A1").Select()
        wb.Save()
    return {"errors": bad, "checks": verdict, "stray": odd}


def clean(path: Path) -> None:
    """The saved file names the folder it was saved in, and who saved it. Neither belongs in public."""
    new = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as old, zipfile.ZipFile(new, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for item in old.infolist():
            data = old.read(item)
            if item.filename == "xl/workbook.xml":
                data = re.sub(rb'<mc:AlternateContent[^>]*><mc:Choice Requires="x15"><x15ac:absPath.*?</mc:AlternateContent>', b"", data, flags=re.S)
            if item.filename == "docProps/core.xml":
                data = re.sub(rb"(<cp:lastModifiedBy>).*?(</cp:lastModifiedBy>)", rb"\1Alex Allen\2", data, flags=re.S)
            if re.search(rb"[A-Za-z]:\\+Users|x15ac:absPath", data):
                raise ValueError(f"{item.filename} still names a folder on this computer")
            out.writestr(item.filename, data)
    shutil.move(new, path)


# ----------------------------------------------------------------------------------------------- proof
def _twin(book: X.Book, name: str) -> list[dict]:
    """Everything the Scenarios and Bonds sheets show, from the Python version."""
    r, classes = book.rates[name], book.bonds.get(name)
    out = []
    for s in M.SCENARIOS:
        got = M.cash(r, s, classes)
        paid = M.pay(got, classes) if classes is not None else None
        total = 0.0 if classes is None else float(classes.original.sum())
        end = 0.0 if paid is None else paid["paid"][-1]
        rows = [got["charged_off"].sum(), got["recovered"].sum(), got["net_loss"].sum(), got["net_loss"].sum() / r.pool, got["interest"].sum(), got["fee"].sum(), got["cash"].sum()]
        rows += [None] * 4 if paid is None else [paid["interest"].sum(), min(total, end), paid["left_over"].sum(), max(0.0, total - end)]
        low = M.break_even(r, classes, s)[0] if classes is not None else np.array([])
        out.append({"rows": rows + [int((got["opening"] > 0).sum()), got["called"].sum()], "owed": [] if paid is None else paid["owed"][-1].tolist(), "break_even": low.tolist()})
    return out


def prove(path: Path, book: X.Book, names: list[str] | None = None, log=print) -> dict:
    """Pick every deal and every scenario in Excel, and compare each number with the Python version."""
    names = names or book.deals.Deal.tolist()
    worst, failed, numbers, began = {"dollars": 0.0, "break-even": 0.0}, [], 0, time.time()
    with excel() as app:
        wb = again(lambda: app.Workbooks.Open(str(Path(path).resolve()), ReadOnly=True))
        app.Calculation = AUTOMATIC
        for n, name in enumerate(names, 1):
            got = again(lambda: compare(wb, name, _twin(book, name)))
            failed, numbers = failed + got["failed"], numbers + got["numbers"]
            worst = {k: max(v, got[k]) for k, v in worst.items()}
            if n % 50 == 0:
                log(f"  {n} of {len(names)} deals compared, {time.time() - began:.0f}s, {len(failed)} differences")
    return {"deals": len(names), "numbers": numbers, "worst": worst, "failed": failed, "seconds": time.time() - began}


def compare(wb, name: str, want: list[dict]) -> dict:
    """One deal: the Scenarios sheet, what each class is left owed, and its break-even in each scenario."""
    deal, results, bonds, checks = (wb.Worksheets(n) for n in ("Deal", "Scenarios", "Bonds", "Checks"))
    out = {"dollars": 0.0, "break-even": 0.0, "numbers": 0, "failed": []}

    def match(what: str, theirs, ours, within: float, kind: str) -> None:
        if ours is None or ours != ours:                     # no such class, or one with no break-even to give
            if isinstance(theirs, float):
                out["failed"].append(f"{name}, {what}: {theirs}, and Python has none")
            return
        gap = abs(theirs - ours) if isinstance(theirs, float) else float("inf")
        out[kind], out["numbers"] = max(out[kind], gap), out["numbers"] + 1
        if gap > within:
            out["failed"].append(f"{name}, {what}: {theirs} and {ours}")

    deal.Range("C5").Value = name
    nth = lambda cells, i: cells[i] if i < len(cells) else None
    for k, s in enumerate(M.SCENARIOS):
        deal.Range("C6").Value = s.name
        if k == 0:                                           # these two show all three scenarios at once
            for i, row in enumerate(results.Range("C13:E25").Value2):
                for j, theirs in enumerate(row):
                    if want[j]["rows"][i] is not None:
                        match(f"{M.SCENARIOS[j].name}, Scenarios row {13 + i}", theirs, want[j]["rows"][i], 1e-6 if i == 3 else 0.5, "dollars")
            for i, row in enumerate(bonds.Range(f"G9:I{8 + X.SLOTS}").Value2):
                for j, theirs in enumerate(row):
                    match(f"{M.SCENARIOS[j].name}, class {i + 1} unpaid", theirs, nth(want[j]["owed"], i), 0.5, "dollars")
        for i, (theirs,) in enumerate(bonds.Range(f"J9:J{8 + X.SLOTS}").Value2):
            match(f"{s.name}, class {i + 1} break-even", theirs, nth(want[k]["break_even"], i), 1e-6, "break-even")
        if not str(checks.Range("C5").Value).startswith("Pass"):
            out["failed"] += [f"{name}, {s.name}: {row[0]}: {row[1]} and {row[2]}" for row in checks.Range(f"B7:F{checks.UsedRange.Rows.Count}").Value if row[4] == "Fail"]
    return out
