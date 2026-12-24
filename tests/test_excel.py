"""The Excel model: how it is written, and the finished file in excel/, read without Excel."""
from __future__ import annotations

import datetime as dt
import re
import zipfile

import numpy as np
import openpyxl
import pandas as pd
import pytest

from alf import dealmodel as M
from alf import excel as X
from alf.results import Results

ERROR = re.compile(r"^#(?:DIV/0!|N/A|NAME\?|NULL!|NUM!|REF!|VALUE!|SPILL!|CALC!)")


def small_book() -> X.Book:
    """Two made-up deals, one still reporting and without a published curve or bonds."""
    rows, balance = [], 1_000_000.0
    for m in range(1, 41):
        line = {"Month": m, "Source": "Reported", "Opening": balance, "Regular principal": round(balance * 0.025, 2), "Paid off early": round(balance * 0.02, 2), "Charged off": round(balance * 0.01, 2), "Other changes": 0.0}
        balance = round(balance - line["Regular principal"] - line["Paid off early"] - line["Charged off"], 2)
        rows.append(line | {"Closing": balance, "Interest": round(line["Opening"] * 0.012, 2), "Recoveries": round(line["Charged off"] * 0.4, 2)})
    months = pd.DataFrame(rows)
    second = months.iloc[:24].copy()
    second.loc[second.Month > 20, "Source"] = "Forecast"
    net = lambda t: float((t["Charged off"] - t.Recoveries)[t.Source == "Reported"].sum())
    fact = {"Kind of pool": "Subprime", "Sold": dt.date(2022, 2, 18), "Year sold": "2022", "Cutoff": dt.date(2022, 1, 31), "First month ends": dt.date(2022, 2, 28), "First month covers": 1, "Loans": 50, "Balance": 1_000_000.0,
            "Average rate": 0.18, "Average score": 580.0, "Used cars": 0.9, "Servicing fee": 0.03}
    deals = pd.DataFrame([{"Deal": "One 2022-1", "Key": "one-2022-1", "Lender": "One", **fact, "Status": "Ended", "Old enough to judge": "Yes", "Balance left": 0.1, "Published loss": 0.2, "Published to early payoff": None, "Reserve account": 10_000.0, "Net loss": net(months)},
                          {"Deal": "Two 2022-1", "Key": "two-2022-1", "Lender": "Two", **fact, "Status": "Still reporting", "Old enough to judge": "No", "Balance left": 0.3, "Published loss": None, "Published to early payoff": None, "Reserve account": 0.0, "Net loss": net(second)}])
    plans = pd.DataFrame([{"Deal": "One 2022-1", **{f"M{a}": min(a, 40) / 40 * 0.2 for a in range(1, X.T + 1)}}])
    classes = pd.DataFrame([{"Deal": "One 2022-1", "Class": c, "Order": i + 1, "Sold for": v, "Rate": r, "Floating": "No"} for i, (c, v, r) in enumerate((("A", 700_000.0, 0.03), ("B", 200_000.0, 0.05)))])
    twin = pd.DataFrame([{"Deal": d, **{f"{s.name} {what}": 0.0 for s in M.SCENARIOS for what in ("net loss", "interest", "to principal", "left for the lender", "break-even")}} for d in deals.Deal])
    return X.Book(deals, pd.concat([months.assign(Deal="One 2022-1"), second.assign(Deal="Two 2022-1")])[["Deal", *months.columns]], plans, classes, twin, {}, {"One 2022-1": classes})


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    path = tmp_path_factory.mktemp("excel") / "model.xlsx"
    book, res = small_book(), Results(path.parent / "none.json")
    deals = pd.DataFrame({"deal": book.deals.Key, "lender_name": book.deals.Lender, "loans": book.deals.Loans, "pool": book.deals.Balance, "net_loss": book.deals["Net loss"], "reconciles": True, "credit_group": "subprime"})
    X.register(res, deals, book)
    X.write(path, book, res, dt.date(2026, 12, 24))
    return openpyxl.load_workbook(path)


def test_the_sheets_that_calculate_hold_formulas_and_no_typed_over_numbers(written):
    allowed = {"Plan vs actual": {"E6"}, "Scenarios": {f"{c}{r}" for c in "CDE" for r in (8, 9, 10)}, "Start": {f"B{r}" for r in range(22, 26)}}
    counted = {"Plan vs actual": "B", "Cash flow": "B", "Engine": "B", "Break-even": "B", "Chart data": "B"}          # the month numbers
    for name in ("Start", "Deal", "Plan vs actual", "Cash flow", "Scenarios", "Bonds", "Checks", "Engine", "Break-even", "Chart data"):
        typed = {c.coordinate for row in written[name].iter_rows() for c in row if isinstance(c.value, (int, float)) and c.column_letter != counted.get(name)}
        if name == "Break-even":                                                                                       # the loss levels, and the zero each running total starts from
            typed = {c for c in typed if not c.endswith("5") and written[name][c].value != 0}
        assert typed <= allowed.get(name, set()), (name, sorted(typed)[:5])


def test_every_name_a_formula_uses_exists(written):
    names, tables = set(written.defined_names), {t for ws in written for t in ws.tables}
    known = {"Reported", "Forecast", "TRUE", "FALSE"}
    for ws in written:
        for row in ws.iter_rows():
            for cell in row:
                text = getattr(cell.value, "text", cell.value)
                if isinstance(text, str) and text.startswith("="):
                    bare = re.sub(r"\"[^\"]*\"|'[^']*'!|\[[^\[\]]*(?:\[[^\]]*\][^\[\]]*)*\]", "", text)
                    used = {w for w in re.findall(r"(?<![A-Za-z_.$!\d])[A-Z][a-z]+(?:_[A-Za-z]+)*(?![A-Za-z_(!\d])", bare)}
                    assert used <= names | tables | known, (ws.title, cell.coordinate, used - names - tables)


def test_the_picker_lists_every_deal_and_the_words_are_plain(written):
    assert written.defined_names["Deal_list"].attr_text == "Deals!$A$5:$A$6" and written["Deal"]["C5"].value == "One 2022-1"
    rules = {str(v.sqref): v.formula1 for v in written["Deal"].data_validations.dataValidation}
    assert rules == {"C5": "Deal_list", "C6": "Scenario_names"}
    words = [c.value for ws in written for row in ws.iter_rows() for c in row if isinstance(c.value, str) and not c.value.startswith("=")]
    assert not [w for w in words if "\u2014" in w or re.search(r"\b(predatory|reckless|hid)\b", w, re.I)]
    assert "every deal here" not in " ".join(words) and "Without them: Two 2022-1." in " ".join(words)


# ------------------------------------------------------------------------------------ the finished file
@pytest.fixture(scope="module")
def finished():
    if not X.PATH.exists():
        pytest.skip("excel/Auto_Loan_Deal_Model.xlsx has not been built")
    return openpyxl.load_workbook(X.PATH, data_only=True)


def rows_of(ws) -> pd.DataFrame:
    rows = list(ws.iter_rows(min_row=X.TOP + 1, values_only=True))
    return pd.DataFrame(rows[1:], columns=rows[0])


def test_the_finished_file_has_no_errors_and_passes_its_own_checks(finished):
    bad = [f"{ws.title}!{c.coordinate}" for ws in finished for row in ws.iter_rows() for c in row if isinstance(c.value, str) and ERROR.match(c.value)]
    assert not bad
    assert finished["Checks"]["C5"].value.startswith("Pass") and finished["Start"]["C27"].value == finished["Checks"]["C5"].value


def test_the_finished_file_holds_the_registrys_numbers(finished):
    res, sheet = Results.load(), rows_of(finished["Results"])
    old = [(k, v, res.entries.get(k, {}).get("value")) for k, v in zip(sheet.Name, sheet.Value) if k not in res.entries or abs(res.value(k) - v) > 1e-9 * max(1, abs(v))]
    assert not old, f"rebuild the workbook with python -m alf excel: {old[:3]}"


def test_python_gives_the_same_answers_from_the_finished_files_own_data(finished):
    deals, months, classes, twin = (rows_of(finished[n]) for n in ("Deals", "Months", "Bond classes", "Python results"))
    names = {"Opening": "opening", "Regular principal": "regular", "Paid off early": "payoffs", "Charged off": "charged_off", "Other changes": "other", "Closing": "closing", "Interest": "interest", "Recoveries": "recovered"}
    by_deal, sold, want = dict(list(months.rename(columns=names).groupby("Deal"))), dict(list(classes.groupby("Deal"))), twin.set_index("Deal")
    picked = finished["Deal"]["C5"].value
    for r in [r for i, r in enumerate(deals.to_dict("records")) if i % 7 == 0 or r["Deal"] == picked]:
        rates = M.rates(by_deal[r["Deal"]], r["Balance"], r["Servicing fee"], int(r["First month covers"]), r["Reserve account"])
        for k, s in enumerate(M.SCENARIOS):
            got = M.cash(rates, s)
            assert got["net_loss"].sum() == pytest.approx(want.loc[r["Deal"], f"{s.name} net loss"], abs=0.5) and got["interest"].sum() == pytest.approx(want.loc[r["Deal"], f"{s.name} interest"], abs=0.5)
            if r["Deal"] in sold:
                bonds = sold[r["Deal"]].rename(columns={"Class": "class", "Sold for": "original", "Rate": "rate"})
                left = M.pay(got, bonds)["left_over"].sum()
                assert left == pytest.approx(want.loc[r["Deal"], f"{s.name} left for the lender"], abs=0.5)
            if r["Deal"] == picked:                                                           # and Excel's own formulas, for the deal the file opens on
                column = finished["Scenarios"][f"{'CDE'[k]}13:{'CDE'[k]}24"]
                assert column[2][0].value == pytest.approx(got["net_loss"].sum(), abs=0.5) and column[4][0].value == pytest.approx(got["interest"].sum(), abs=0.5)
                assert column[9][0].value == pytest.approx(left, abs=0.5) and column[11][0].value == int((got["opening"] > 0).sum())


def test_the_finished_file_says_nothing_about_the_computer_it_was_made_on():
    if not X.PATH.exists():
        pytest.skip("excel/Auto_Loan_Deal_Model.xlsx has not been built")
    with zipfile.ZipFile(X.PATH) as z:
        for name in z.namelist():
            assert not re.search(rb"[A-Za-z]:\\\\?Users|absPath|OneDrive", z.read(name)), name
        assert any("pivotTable" in n for n in z.namelist()) and any("slicer" in n for n in z.namelist())
