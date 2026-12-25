"""The Power BI report: its data, its model's text files, and that its own numbers match the study's."""
from __future__ import annotations

import json
import re
import zipfile

import pandas as pd
import pyarrow.parquet as pq
import pytest
from pypdf import PdfReader

from alf import config, powerbi as P
from alf.results import Results

FOLDER = config.ROOT / "powerbi"
MODEL = FOLDER / "Auto_Loan_Report.SemanticModel" / "definition"
TEXT = [p for p in FOLDER.rglob("*") if p.suffix in {".tmdl", ".json", ".pbip", ".pbir", ".pbism", ".csv", ".md"}]


def test_no_group_in_the_report_has_fewer_than_thirty_loans():
    small = P.smallest_groups()
    assert min(small.values()) >= config.MIN_GROUP, small


def test_the_files_use_only_types_every_power_bi_reads():
    for table in P.TABLES:
        kinds = {str(f.type) for f in pq.read_schema(P.OUT / f"{table}.parquet")}
        assert kinds <= {"string", "date32[day]", "double", "int64"}, (table, kinds)


def test_no_file_holds_the_name_of_a_computer_or_its_user():
    folder = re.compile(r"[A-Za-z]:\\{1,2}Users|/Users/|/home/", re.I)
    assert len(TEXT) > 50 and not [p.name for p in TEXT if folder.search(p.read_text(encoding="utf-8"))]
    saved = FOLDER / "Auto_Loan_Report.pbix"
    if saved.exists():
        with zipfile.ZipFile(saved) as z:
            for name in z.namelist():
                raw = z.read(name)
                assert not folder.search(raw.decode("latin-1").replace("\0", "")), name


def said(visual: dict) -> set[str]:
    """A visual's titles, texts and fields. Power BI Desktop adds settings of its own when it saves, so those are left out."""
    return set(re.findall(r'"(?:Property|queryRef|nativeQueryRef|displayName|Value|value)": "([^"]+)"', json.dumps(visual)))


def test_the_saved_report_has_the_projects_pages():
    """The .pbix is saved by hand, so it can fall behind the project. The data inside it can't be read here; the next test covers the PDF."""
    folder = FOLDER / "Auto_Loan_Report.Report" / "definition"
    project = {p.relative_to(folder).as_posix(): said(json.loads(p.read_text(encoding="utf-8"))) for p in folder.rglob("visual.json")}
    with zipfile.ZipFile(FOLDER / "Auto_Loan_Report.pbix") as z:
        saved = {n.removeprefix("Report/definition/"): said(json.loads(z.read(n).decode("utf-8-sig"))) for n in z.namelist() if n.endswith("visual.json")}
    assert sorted(saved) == sorted(project)
    assert not {k: project[k] - saved[k] for k in project if project[k] - saved[k]}


def test_the_pdf_prints_the_lender_figures_the_engine_gave():
    pages = [" ".join(p.extract_text().split()) for p in PdfReader(FOLDER / "Auto_Loan_Report.pdf").pages]
    assert len(pages) == 4
    shown = {"Return after losses": "{:.1%}", "Recovery rate": "{:.1%}", "Loss against published": "{:.1%}", "60+ days late": "{:.2%}"}
    checked = pd.read_csv(FOLDER / "measures_checked.csv")
    checked = checked[(checked.page == "Lenders") & (checked["for"] != "all deals") & checked.measure.isin(shown)]
    assert len(checked) > 60
    missing = []
    for lender, measure, value in zip(checked["for"], checked.measure, checked.study):
        rows = re.findall(re.escape(lender) + r" \d+ \$[\d.]+B(.*?)(?=\$|Total)", pages[1])
        if not any(shown[measure].format(value) in row for row in rows):
            missing.append((lender, measure, shown[measure].format(value)))
    assert not missing


def test_the_data_folder_is_one_setting():
    text = (MODEL / "expressions.tmdl").read_text(encoding="utf-8")
    assert 'expression Folder = "C:\\auto-loan-forensics\\powerbi\\data\\"' in text
    tables = [p.read_text(encoding="utf-8") for p in (MODEL / "tables").glob("*.tmdl")]
    read = [name for t in tables for name in re.findall(r'File\.Contents\s*\(\s*Folder\s*&\s*"([^"]+)"', t)]
    assert sorted(read) == sorted(f"{t}.parquet" for t in P.TABLES)


def test_every_measure_is_explained():
    text = (MODEL / "tables" / "Report measures.tmdl").read_text(encoding="utf-8")
    lines = text.splitlines()
    measures = [i for i, line in enumerate(lines) if line.startswith("\tmeasure ")]
    assert len(measures) >= 35
    for i in measures:
        assert lines[i - 1].startswith("\t/// ") and len(lines[i - 1]) > 20, lines[i]


def test_the_model_is_a_star():
    """Every relationship runs from a table of facts to a table that describes them, and filters one way."""
    text = (MODEL / "relationships.tmdl").read_text(encoding="utf-8")
    ends = [(a.strip("'"), b.strip("'")) for a, b in re.findall(r"fromColumn: ('[^']+'|\w+)\..*\n\ttoColumn: ('[^']+'|\w+)\.", text)]
    facts = {"Deal months", "Loan groups", "Group cash", "Lender cash"}
    assert len(ends) == text.count("relationship ") and {a for a, _ in ends} == facts and not {b for _, b in ends} & facts
    assert "bothDirections" not in text and {b for _, b in ends} == {"Deal", "Lender", "Kind of pool", "Year sold", "Date", "Rate band", "Score band"}


def test_power_bi_works_out_the_same_numbers_as_the_study():
    """measures_checked.csv is what Power BI's own engine answered for every figure and chart point the report
    opens with. It has to match the registry as it is now, so it goes stale when the numbers change."""
    seen, entries = pd.read_csv(P.CHECKED), Results.load().entries
    assert len(seen) > 4000
    both = seen.dropna(subset=["study", "power_bi"])
    assert seen.study.isna().eq(seen.power_bi.isna()).all() and all(P.agree(a, b) for a, b in zip(both.study, both.power_bi))
    named = both.dropna(subset=["registry"])
    off = [r.registry for r in named.itertuples() if r.registry not in entries or not P.agree(r.power_bi, float(entries[r.registry]["value"]))]
    assert len(named) > 2500 and not off, off[:10]


def test_losses_are_set_against_the_published_number_once_a_deal_has_a_year_behind_it():
    part = pd.DataFrame(dict(deal=["old", "old", "young", "silent"], pool_sold=[1000.0, 0.0, 1000.0, 1000.0], net_loss=[10.0, 20.0, 9.0, 5.0], planned_net_loss=[20.0, 20.0, 1.0, float("nan")],
                             charged_off=[40.0, 40.0, 20.0, 0.0], recovered=[10.0, 20.0, 11.0, 0.0], sold_first=[0.0, 20.0, 0.0, 0.0]))
    got = P.losses(part, {"old"})
    assert got["against"] == pytest.approx(30 / 40) and got["published"] == 1 and got["net"] == pytest.approx(44 / 3000)
    assert P.losses(part[part.deal == "young"], {"old"})["against"] is None


def test_the_sale_of_the_car_counts_as_money_back_even_when_it_is_booked_as_principal():
    """Two lenders with the same bad loan: $100 owed and a car sold for $60. One writes off 100 and recovers 60, the other writes off 40."""
    row = dict(deal="x", pool_sold=1000.0, net_loss=40.0, planned_net_loss=0.0)
    first, second = (pd.DataFrame([{**row, "charged_off": a, "recovered": b, "sold_first": c}]) for a, b, c in ((100.0, 60.0, 0.0), (40.0, 0.0, 60.0)))
    assert P.losses(first, set())["back"] == P.losses(second, set())["back"] == pytest.approx(0.6)
    assert P.losses(second.assign(charged_off=0.0), set())["back"] is None           # Ally's reports give only what is left after recoveries


def test_a_wrong_figure_stops_the_build(tmp_path):
    res = Results(tmp_path / "results.json")
    res.add("a.return", 0.0772, "7.7%", "x"), res.add("a.loans", 1000, "1,000", "x"), res.add("powerbi.old", 1, "1", "x")
    fine = P.Figure("Pricing", "Return after losses", "all", 0.07721, "a.return")
    got = P.prove(res, [fine, P.Figure("Pricing", "Loans judged", "all", 1000, "a.loans"), P.Figure("Lenders", "60+ days late", "Acme", 0.0241, "powerbi.lender.acme.late_60", True)])
    assert not got["wrong"] and got["compared"] == 2 and res.entries["powerbi.lender.acme.late_60"]["text"] == "2.41%" and "powerbi.old" not in res.entries
    for value, key in ((0.0791, "a.return"), (None, "a.return"), (0.05, "not.there")):
        assert P.prove(res, [P.Figure("Pricing", "Return after losses", "all", value, key)])["wrong"]


@pytest.mark.parametrize("a, b, same", [(0.077296, 0.077298, True), (0.07745, 0.07755, False), (0.0774, 0.0776, False), (690280961109.26, 690280961109.2604, True), (100.0, 100.01, False)])
def test_two_figures_agree_when_a_reader_could_not_tell_them_apart(a, b, same):
    assert P.agree(a, b) is same
