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

NAMES = {"Month": "month", "Source": "source", "Opening": "opening", "Regular principal": "regular", "Paid off early": "payoffs", "Charged off": "charged_off", "Other changes": "other", "Closing": "closing", "Interest": "interest",
         "Other cash paid in": "outside", "Recoveries": "recovered"}
ERROR = re.compile(r"^#(?:DIV/0!|N/A|NAME\?|NULL!|NUM!|REF!|VALUE!|SPILL!|CALC!)")


def small_book() -> X.Book:
    """Two made-up deals, one still reporting and without a published curve or bonds."""
    rows, balance = [], 1_000_000.0
    for m in range(1, 41):
        line = {"Month": m, "Source": "Reported", "Opening": balance, "Regular principal": round(balance * 0.025, 2), "Paid off early": round(balance * 0.02, 2), "Charged off": round(balance * 0.01, 2), "Other changes": 0.0}
        balance = round(balance - line["Regular principal"] - line["Paid off early"] - line["Charged off"], 2)
        rows.append(line | {"Closing": balance, "Interest": round(line["Opening"] * 0.012, 2), "Other cash paid in": 500.0 if m == 5 else 0.0, "Recoveries": round(line["Charged off"] * 0.4, 2), "Bonds owed, reported": 430_000.0 if m == 12 else np.nan})
    months = pd.DataFrame(rows)
    second = months.iloc[:24].copy()
    second.loc[second.Month > 20, "Source"] = "Forecast"
    net = lambda t: float((t["Charged off"] - t.Recoveries)[t.Source == "Reported"].sum())
    fact = {"Kind of pool": "Subprime", "Sold": dt.date(2022, 2, 18), "Year sold": "2022", "Cutoff": dt.date(2022, 1, 31), "First month ends": dt.date(2022, 2, 28), "First month covers": 1, "Loans": 50, "Balance": 1_000_000.0,
            "Average rate": 0.18, "Average score": 580.0, "Used cars": 0.9, "Servicing fee": 0.03}
    deals = pd.DataFrame([{"Deal": "One 2022-1", "Key": "one-2022-1", "Lender": "One", **fact, "Status": "Ended", "Old enough to judge": "Yes", "Balance left": 0.1, "Published loss": 0.2, "Published to early payoff": None, "Reserve account": 10_000.0, "Net loss": net(months), "Paid in by the lender": 500.0},
                          {"Deal": "Two 2022-1", "Key": "two-2022-1", "Lender": "Two", **fact, "Status": "Still reporting", "Old enough to judge": "No", "Balance left": 0.3, "Published loss": None, "Published to early payoff": None, "Reserve account": 0.0, "Net loss": net(second), "Paid in by the lender": 0.0}])
    plans = pd.DataFrame([{"Deal": "One 2022-1", **{f"M{a}": min(a, 40) / 40 * 0.2 for a in range(1, X.T + 1)}}])
    classes = pd.DataFrame([{"Deal": "One 2022-1", "Class": c, "Order": i + 1, "Sold for": v, "Rate": r, "Floating": "No"} for i, (c, v, r) in enumerate((("A", 700_000.0, 0.03), ("B", 200_000.0, 0.05)))])
    twin = pd.DataFrame([{"Deal": d, **{f"{s.name} {what}": 0.0 for s in M.SCENARIOS for what in ("net loss", "interest", "to principal", "left for the lender", "break-even")}} for d in deals.Deal])
    bonds = classes.rename(columns={"Class": "class", "Sold for": "original", "Rate": "rate"})
    rates = {d: M.rates(t.rename(columns=NAMES), 1_000_000.0, 0.03, 1, held) for d, t, held in (("One 2022-1", months, 10_000.0), ("Two 2022-1", second, 0.0))}
    return X.Book(deals, pd.concat([months.assign(Deal="One 2022-1"), second.assign(Deal="Two 2022-1")])[["Deal", *months.columns]], plans, classes, twin, rates, {"One 2022-1": bonds})


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    path = tmp_path_factory.mktemp("excel") / "model.xlsx"
    book, res = small_book(), Results(path.parent / "none.json")
    deals = pd.DataFrame({"deal": book.deals.Key, "lender_name": book.deals.Lender, "loans": book.deals.Loans, "pool": book.deals.Balance, "net_loss": book.deals["Net loss"], "reconciles": True, "credit_group": "subprime"})
    X.register(res, deals, book)
    X.measure(res, book, every=1)
    X.write(path, book, res, dt.date(2026, 12, 24))
    out = openpyxl.load_workbook(path)
    out.saved_at = path
    return out


def test_the_sheets_that_calculate_hold_formulas_and_no_typed_over_numbers(written):
    allowed = {"Plan vs actual": {"E6"}, "Scenarios": {f"{c}{r}" for c in "CDE" for r in (8, 9, 10)}, "Start": {f"B{r}" for r in range(22, 26)}}
    counted = {"Plan vs actual": "B", "Cash flow": "B", "Engine": "B", "Break-even": "B", "Chart data": "B"}          # the month numbers
    for name in ("Start", "Deal", "Plan vs actual", "Cash flow", "Scenarios", "Bonds", "Checks", "Engine", "Break-even", "Chart data"):
        typed = {c.coordinate for row in written[name].iter_rows() for c in row if isinstance(c.value, (int, float)) and c.column_letter != counted.get(name)}
        if name == "Break-even":                                                                                       # the first loss levels, and the zero each running total starts from
            levels = {c.coordinate for c in written[name][5] if isinstance(c.value, (int, float))}
            assert len(levels) == len(M.LEVELS)
            typed = {c for c in typed - levels if written[name][c].value != 0}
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


def test_nine_more_losses_are_tried_between_the_two_the_lowest_class_falls_between(written):
    row = [getattr(c.value, "text", c.value) for c in written["Break-even"][5] if c.value is not None][1:]
    assert len(row) == len(M.LEVELS) + M.BETWEEN + 1 and row[-1] == "Picked scenario"
    assert all(isinstance(x, str) and "Lowest_pays" in x for x in row[len(M.LEVELS):-1])


def test_loss_charts_show_hundredths_of_a_percent(written):
    """On a prime deal the steps are under a tenth of a point, and "0%" at every one of them says nothing."""
    with zipfile.ZipFile(written.saved_at) as z:
        charts = [z.read(n).decode() for n in z.namelist() if n.startswith("xl/charts/chart")]
    losses = [c for c in charts if "Cumulative net loss" in c or "Losses against" in c]
    assert len(losses) == 3 and all('formatCode="0.00%"' in c and 'formatCode="0%"' not in c for c in losses)


def test_a_month_with_no_planned_loss_says_so(written):
    """A published curve is level before the first losses and after the last, and falls where late recoveries outrun the charge-offs, as CarMax's do at the end."""
    flags = [written["Plan vs actual"][f"{column}{X.PLAN_ROW + 40}"].value for column in "IN"]
    assert all('"No loss planned"' in f and "yet" not in f for f in flags)
    widths = [written["Plan vs actual"].column_dimensions[column].width for column in "IN"]
    assert min(widths) >= len("No loss planned") + 2, "the flag would be cut off by the column beside it"


def test_the_notes_beside_the_settings_are_short_enough_to_read_and_print(written):
    ws = written["Scenarios"]
    assert max(len(ws[f"G{r}"].value) for r in (8, 9, 10)) <= 90
    under = " ".join(str(ws[f"B{r}"].value) for r in (27, 28))
    assert "Ford, BMW, Capital One, Fifth Third and Hyundai take all or part of the car's sale off" in under


def test_the_last_report_is_named_among_the_months_the_bonds_are_compared_at(written):
    """A deal with two reports shows months 12, 24, 36 and then 2."""
    cells = [written["Bonds"][f"B{X.OWED_ROW + 1 + i}"] for i in range(len(X.AGES) + 1)]
    assert cells[-1].value == "=Months_reported" and "Last" in cells[-1].number_format
    assert not any("Last" in c.number_format for c in cells[:-1])


def test_the_notes_under_the_bonds_fit_beside_the_table_to_their_right(tmp_path):
    """They run across empty cells and would be cut off at column M, where the loss levels start."""
    from alf.results import Results
    res = Results(tmp_path / "r.json")
    for kind, gap in (("subprime", 9.2), ("near-prime", 8.4), ("prime", 4.2)):
        res.add(f"excel.owed.24.{kind}.ahead", gap / 100, f"{gap}", "made up")
    res.add("excel.cushion.middle", 0.001, "0.1", "made up"), res.add("excel.cushion.one_in_twenty", 0.028, "2.8", "made up")
    lines = X.bond_notes(res)
    assert len(lines) == 4 and max(len(x) for x in lines) <= X.FITS and "9.2 points" in lines[1] and "4.2 in the middle prime deal" in lines[1] and "8.4" not in lines[1]
    assert len(X.bond_notes(Results(tmp_path / "none.json"))) == 2


def test_what_is_measured_is_what_the_notes_look_for(tmp_path, monkeypatch):
    from alf.results import Results
    deals = pd.DataFrame({"deal": ["a", "b", "c"], "kind": ["Subprime", "Near-prime", "Prime"], "owed_12": -0.05, "owed_24": [-0.092, -0.084, -0.042], "owed_36": np.nan, "simple": 0.31, "released": 0.30})
    reads = pd.DataFrame({"deal": ["a"], "scenario": ["Base"], "class": [0], "read": [0.300], "exact": [0.301]})
    monkeypatch.setattr(X, "compared", lambda book, every: (deals, reads))
    res = Results(tmp_path / "none.json")
    X.measure(res, None)
    lines = X.bond_notes(res)
    assert "9.2 points" in lines[1] and "4.2 in the middle prime deal" in lines[1] and "1.0 points lower in the middle deal" in lines[2]


def test_the_bond_model_is_held_against_the_trusts_reports():
    deals, reads = X.compared(small_book(), every=1)
    one = deals.set_index("deal").loc["One 2022-1"]
    book = small_book()
    owed = M.pay(M.cash(book.rates["One 2022-1"], M.SCENARIOS[0], book.bonds["One 2022-1"]), book.bonds["One 2022-1"])["owed"].sum(axis=1)
    assert one["owed_12"] == pytest.approx((owed[11] - 430_000) / 1_000_000) and np.isnan(one["owed_24"])                  # month 24's report can't be read
    assert one["released"] <= one["simple"] and len(deals) == 1                                                             # the other deal has no bonds on file
    assert len(reads) == 2 * len(M.SCENARIOS) and (reads.read - reads.exact).abs().max() < 0.005


def test_what_lenders_paid_in_is_registered_from_its_own_table(tmp_path):
    book, res = small_book(), Results(tmp_path / "none.json")
    deals = pd.DataFrame({"deal": book.deals.Key, "lender_name": book.deals.Lender, "loans": 50, "pool": 1e6, "net_loss": 1.0, "reconciles": True, "credit_group": "subprime"})
    paid_in = pd.DataFrame({"deal": ["one-2022-1", "one-2022-1", "two-2022-1", "left-out-1"], "month": [5, 6, 1, 1], "source": ["lender", "lender", "account", "lender"], "what": ["cash", "fee", "cash", "cash"], "amount": [500.0, 20.0, 7.0, 9.0]})
    X.register(res, deals, book, paid_in)
    assert (res.value("excel.paid_in.lender"), res.value("excel.paid_in.lender_deals"), res.value("excel.paid_in.account"), res.value("excel.paid_in.all")) == (520.0, 1, 7.0, 527.0)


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
    by_deal, sold, want = dict(list(months.rename(columns=NAMES).groupby("Deal"))), dict(list(classes.rename(columns={"Class": "class", "Sold for": "original", "Rate": "rate"}).groupby("Deal"))), twin.set_index("Deal")
    picked = finished["Deal"]["C5"].value
    for r in [r for i, r in enumerate(deals.to_dict("records")) if i % 7 == 0 or r["Deal"] == picked]:
        rates, bonds = M.rates(by_deal[r["Deal"]], r["Balance"], r["Servicing fee"], int(r["First month covers"]), r["Reserve account"]), sold.get(r["Deal"])
        for k, s in enumerate(M.SCENARIOS):
            got = M.cash(rates, s, bonds)
            assert got["net_loss"].sum() == pytest.approx(want.loc[r["Deal"], f"{s.name} net loss"], abs=0.5) and got["interest"].sum() == pytest.approx(want.loc[r["Deal"], f"{s.name} interest"], abs=0.5)
            if bonds is not None:
                paid = M.pay(got, bonds)
                left = paid["left_over"].sum()
                assert left == pytest.approx(want.loc[r["Deal"], f"{s.name} left for the lender"], abs=0.5)
                assert k or r["Status"] != "Ended" or paid["owed"][-1].sum() < 0.5, f"{r['Deal']} has ended, and the base case leaves bonds unpaid"
            if r["Deal"] == picked:                                                           # and Excel's own formulas, for the deal the file opens on
                column = finished["Scenarios"][f"{'CDE'[k]}13:{'CDE'[k]}25"]
                assert column[2][0].value == pytest.approx(got["net_loss"].sum(), abs=0.5) and column[4][0].value == pytest.approx(got["interest"].sum(), abs=0.5)
                assert column[9][0].value == pytest.approx(left, abs=0.5) and column[11][0].value == int((got["opening"] > 0).sum()) and column[12][0].value == pytest.approx(got["called"].sum(), abs=0.5)


def test_the_finished_file_says_nothing_about_the_computer_it_was_made_on():
    if not X.PATH.exists():
        pytest.skip("excel/Auto_Loan_Deal_Model.xlsx has not been built")
    with zipfile.ZipFile(X.PATH) as z:
        for name in z.namelist():
            assert not re.search(rb"[A-Za-z]:\\\\?Users|absPath|OneDrive", z.read(name)), name
        assert any("pivotTable" in n for n in z.namelist()) and any("slicer" in n for n in z.namelist())
