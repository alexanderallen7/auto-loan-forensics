"""The weekly update, run against a pretend sec.gov: what it reads, what it refuses and what it writes."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import random

import duckdb
import numpy as np
import pytest

from alf import ahead as A
from alf import cubes, groups, live, sitedata, update
from alf.results import Results
from alf.sec.client import Client

from made_up import loan_xml, record, zipped
from test_sec_access import Server, quiet  # noqa: F401

STUDY_DAY, TODAY = dt.date(2026, 12, 24), dt.date(2027, 1, 20)
FIRST, NOVEMBER, DECEMBER = "2026-01", "2026-11", "2026-12"
POOL, LOANS = 12_000_000.0, 600
CIK = {"toyota-2025-c": 11, "toyota-2025-d": 12, "toyota-2023-a": 13}
OPEN = ("toyota-2025-c", "toyota-2025-d")
SCORES = (450, 560, 650, 750, 820)


def number(deal: str, year: int, n: int) -> str:
    return f"{CIK.get(deal, 99):010d}-{year % 100}-{n:06d}"


# --------------------------------------------------------------------------------------- filings
def loans(month: str, each: float = 9_000.0, count: int = LOANS, **over) -> bytes:
    """A month's loan file: 60 loans 95 days late, 60 loans 45 days late and the rest on time, all owing the same."""
    rng = random.Random(3)
    year, m = int(month[:4]), int(month[5:])
    last = (dt.date(year + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)).day
    rows = [record(i, rng, **{"reportingPeriodBeginningDate": f"{m:02d}-01-{year}", "reportingPeriodEndingDate": f"{m:02d}-{last}-{year}", "obligorCreditScore": str(SCORES[i % 5]),
                              "currentDelinquencyStatus": "95" if i < 60 else "45" if i < 120 else "0", "reportingPeriodBeginningLoanBalanceAmount": f"{each + 300:.2f}", "actualPrincipalCollectedAmount": "300.00",
                              "reportingPeriodActualEndBalanceAmount": f"{each:.2f}"} | over) for i in range(count)]
    return loan_xml(rows)


def report(month: str, left: float = 5_400_000.0, off: float = 40_000.0, net: float = 25_000.0, total: float = 325_000.0) -> bytes:
    year, m = int(month[:4]), int(month[5:])
    last = (dt.date(year + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)).day
    lines = [f"for the Collection Period {m:02d}/01/{year} through {m:02d}/{last}/{year}", f"Receivables Pool Balance | {POOL:,.2f} | {left + 180_000:,.2f} | {left:,.2f}", "Number of Contracts | 900 | 620 | 600",
             f"Gross Principal of Liquidated Receivables | {off:,.2f}", f"Net Credit Losses | {net:,.2f} | {total:,.2f}"]
    table = "".join(f"<tr>{''.join(f'<td>{c}</td>' for c in line.split(' | '))}</tr>" for line in lines)
    return ("<SEC-HEADER>\n<ACCEPTANCE-DATETIME>20270115101500\n</SEC-HEADER>\n<DOCUMENT>\n<TYPE>EX-99.1\n<FILENAME>r.htm\n<TEXT>\n<html><body><table>" + table + "</table></body></html>\n</TEXT>\n</DOCUMENT>\n").encode()


class Sec:
    """A pretend EDGAR: filings are added one by one, and it writes the index."""

    def __init__(self):
        self.files, self.rows, self.count = {}, [], 0

    def file(self, deal: str, form: str, filed: dt.date, body: bytes, name: str = "") -> str:
        self.count += 1
        accession, cik = number(deal, filed.year, self.count), CIK.get(deal, 99)
        self.rows.append((form, name or f"Toyota Auto Receivables {deal[7:].upper()} Owner Trust", cik, filed, accession))
        if form.startswith("ABS-EE"):
            self.files[f"edgar/data/{cik}/{accession.replace('-', '')}/{accession}.zip"] = zipped({"ex102.xml": body})
        else:
            self.files[f"edgar/data/{cik}/{accession}.txt"] = body
        return accession

    def server(self) -> Server:
        for year, quarter in ((2026, 4), (2027, 1), (2027, 2)):
            some = [r for r in self.rows if (r[3].year, (r[3].month + 2) // 3) == (year, quarter)]
            text = "".join(f"{form:<12}{name:<62}{cik:<12}{filed}  edgar/data/{cik}/{accession}.txt\n" for form, name, cik, filed, accession in some)
            self.files[f"edgar/full-index/{year}/QTR{quarter}/form.idx"] = ("Form Type   Company Name\n-----\n" + text).encode()
        return Server(self.files)


# ----------------------------------------------------------------------------- what the study left behind
@pytest.fixture
def place(tmp_path, quiet):  # noqa: F811
    """The small files and the site's data for three deals: two still open, one ended."""
    folder, data, registry = tmp_path / "live", tmp_path / "data", tmp_path / "live.json"
    shape = (3, A.BANDS, A.BUCKETS, A.STAGES, A.PARTS)
    rate = np.zeros(shape) + np.array([0.002, 0.01, 0.05, 0.2, 0.4])[None, None, :, None, None]
    folder.mkdir()
    (folder / "table.json").write_text(json.dumps({"made": str(STUDY_DAY), "through": NOVEMBER, "settings": {"window": 48, "lender": 1.0, "deal": 0.75}, "ranges": {k: [[-0.4, 0.5], [-0.5, 0.6]] for k in ("12", "24", "60")},
                                                   "rate": rate.tolist(), "held": np.full(shape, 1e6).tolist(), "late_back": np.full((3, A.STAGES, A.PARTS), 0.05).tolist()}), encoding="utf-8")
    first = {"toyota-2025-c": FIRST, "toyota-2025-d": FIRST, "toyota-2023-a": "2023-01"}
    deals = [{"deal": d, "lender": "toyota", "credit_group": "prime", "sec_cik": str(CIK[d]), "pool_usd": str(POOL), "first_month": first[d], "first_age": "1", "ended": str(d not in OPEN), "published_loss_share": "0.001" if d == OPEN[0] else ""} for d in sorted(CIK)]
    months, files, filings, facts = [], [], [], []
    for d in CIK:
        start = live.period_of(first[d])
        upto = live.period_of(NOVEMBER) if d in OPEN else start + 40
        for p in range(start, upto + 1):
            n = p - start + 1
            filed = dt.date((p + 1) // 12, (p + 1) % 12 + 1, 15)
            left = 0 if d not in OPEN and p == upto else round(POOL - n * 580_000) if d in OPEN else round(POOL * (1 - n / 42))
            months.append({"deal": d, "month": live.month_text(p), "filed": str(filed), "balance_left_usd": str(left), "charged_off_usd": "50000", "recovered_usd": "20000", "net_loss_to_date_usd": str(30_000 * min(n, 10)),
                           "sec_accession": f"old-{d}-{n}"})
            if d in OPEN:
                files.append(live.file_row(d, p, filed, f"file-{d}-{n}", "ab", LOANS, left, left * 0.1, None))
                filings.append({"deal": d, "form": "ABS-EE", "filed": str(filed), "sec_accession": f"file-{d}-{n}", "read_on": str(STUDY_DAY), "became": "in the study"})
        mine = [m for m in months if m["deal"] == d]
        age, last = len(mine), mine[-1]
        facts.append({"deal": d, "name": f"Toyota {d[7:].upper()}", "lender": "toyota", "sold": dt.date(int(d[7:11]), 6, 1), "credit_group": "prime", "loans": 900, "pool": POOL, "score": 760.0, "rate": 0.04, "published_life": None,
                      "net_loss_share": float(last["net_loss_to_date_usd"]) / POOL, "age": age, "pool_left": float(last["balance_left_usd"]) / POOL, "late_60": 0.1 if d in OPEN else None, "ended": d not in OPEN, "reconciles": True})
    state = live.state_rows(OPEN[0], NOVEMBER, [live.Cell(1, 9, 0, 4, 610, 5_620_000.0)]) + live.state_rows(OPEN[1], NOVEMBER, [live.Cell(1, 9, 0, 4, 610, 5_620_000.0)])
    starts = [live.start_row(d, live.month_text(live.period_of(first[d]) + m - 1), np.cumsum(np.r_[0, np.full(A.PARTS, 40_000.0)])) for d in sorted(CIK) for m in range(3, 11 if d in OPEN else 40, 3)]
    starts += [live.start_row(d, live.month_text(live.period_of(first[d]) - 1), np.cumsum(np.r_[0, np.full(A.PARTS, 40_000.0)])) for d in OPEN]
    for name, rows in (("deals", deals), ("state", state), ("starts", sorted(starts, key=lambda r: (r["deal"], r["month"]))), ("files", files), ("filings", filings), ("forecasts", [])):
        live.write_rows(folder / f"{name}.csv", live.COLUMNS[name], rows)
    live.write_rows(data / "csv" / "deal_months.csv", live.MONTH_COLUMNS, months)

    store = live.read(folder, data / "csv" / "deal_months.csv")
    live.add_forecasts(store, live.forecast(store, live.history(store), STUDY_DAY))
    store.save()
    now = live.current(store).set_index("deal")
    sitedata.write("deals", {"columns": sitedata.DEAL_COLUMNS, "rows": [[f[c] for c in sitedata.DEAL_COLUMNS] for f in facts], "lenders": {"toyota": "Toyota"}}, data)
    lines = []
    for f in facts:
        mine = [m for m in months if m["deal"] == f["deal"]]
        net = [float(m["net_loss_to_date_usd"]) / POOL for m in mine]
        lines.append({"deal": f["deal"], "name": f["name"], "year": f["sold"].year, "ended": f["ended"], "age": list(range(1, len(mine) + 1)), "net": net, "published": None})
        sitedata.write(f"deals/{f['deal']}", {**f, "cik": CIK[f["deal"]], "net_loss": float(mine[-1]["net_loss_to_date_usd"]), "last": "November 2026", "hundred": {"paying": [1.0] * (len(mine) + 1)}, "ahead": now.reset_index().to_dict("records")[0] if f["deal"] in OPEN else None,
                                              "months": {"age": list(range(1, len(mine) + 1)), "month": [live.period_of(m["month"]) for m in mine], "net": net, "left": [float(m["balance_left_usd"]) / POOL for m in mine],
                                                         "charged_off": [50000] * len(mine), "recovered": [20000] * len(mine), "late_60": [0.1] * len(mine), "filed": [m["filed"] for m in mine], "accession": [m["sec_accession"] for m in mine]}}, data)
    sitedata.write("lenders/toyota", {"lender": "toyota", "columns": sitedata.DEAL_COLUMNS, "rows": [[f[c] for c in sitedata.DEAL_COLUMNS] for f in facts], "lines": lines}, data)
    sitedata.write("open", sitedata.open_page(live.current(store), facts), data)
    sitedata.save_csv("deals.csv", [{"deal": f["deal"], "months": f["age"], "ended": f["ended"], "net_loss_share": f["net_loss_share"], "balance_left_share": f["pool_left"], "late_60_share": f["late_60"]} for f in facts], data)
    sitedata.save_csv("open_deals.csv", sitedata.open_table(live.current(store), facts), data)

    class Place:
        months_path = data / "csv" / "deal_months.csv"

        def __init__(self):
            self.folder, self.data, self.registry, self.sec, self.said = folder, data, registry, Sec(), []

        def run(self, today=TODAY, server=None, again=False):
            client = Client(contact="someone@example.com", limiter=quiet, session_factory=lambda: server or self.sec.server())
            return update.run(client, today, folder=self.folder, data=self.data, registry=self.registry, say=self.said.append, again=again)

        def store(self):
            return live.read(self.folder, self.months_path)

        def json(self, name):
            return json.loads((self.data / f"{name}.json").read_text(encoding="utf-8"))

        def contents(self):
            return {str(p.relative_to(tmp_path)): p.read_bytes() for p in sorted(tmp_path.rglob("*")) if p.is_file() and p.suffix in (".csv", ".json")}
    return Place()


def december(place, deal=OPEN[0], filed=dt.date(2027, 1, 15), **over):
    return place.sec.file(deal, "ABS-EE", filed, loans(DECEMBER, **over)), place.sec.file(deal, "10-D", filed, report(DECEMBER))


# ------------------------------------------------------------------------------------ small pieces
def test_score_bands_and_lateness_are_the_ones_the_study_uses():
    score = np.array([np.iinfo(np.int32).min, 0, 249, 250, 499, 500, 539, 540, 619, 620, 700, 779, 780, 900, 901])
    days = np.array([-1, 0, 1, 29, 30, 59, 60, 89, 90, 400])
    listed = lambda column, values: ", ".join("null" if v < 0 and column == "score" else str(v) for v in values)
    sql = lambda what, column, values: [r[0] for r in duckdb.sql(f"select {what} from (select unnest([{listed(column, values)}]::int[]) {column})").fetchall()]
    assert groups.score_band(score).tolist() == sql(groups.SQL["score_band"], "score", score)
    assert cubes.lateness(days).tolist() == sql(cubes.LATE, "days_late", days)


# ----------------------------------------------------------------------------------- a normal week
def test_a_new_month_is_read_into_the_small_files(place):
    zipped_file, _ = december(place)
    got = place.run()
    assert got.read == 2 and not got.trouble and not got.waiting
    store = place.store()
    mine = [r for r in store.state if r["deal"] == OPEN[0]]
    assert {r["month"] for r in mine} == {DECEMBER}
    # 600 loans at $9,000: 60 are 95 days late, 60 are 45 days late, and the scores repeat every five loans.
    want = np.zeros((A.BANDS, A.BUCKETS))
    for i in range(LOANS):
        want[1 + int(np.searchsorted((500, 540, 580, 620, 660, 700, 740, 780), SCORES[i % 5], side="right")), 4 if i < 60 else 2 if i < 120 else 0] += 1
    assert live.cells_of(mine) == live.cells(want, want * 9_000.0)
    file, month, log = [r for r in store.files if r["deal"] == OPEN[0]][-1], [r for r in store.months if r["deal"] == OPEN[0]][-1], store.filings[-2:]
    assert file == {"deal": OPEN[0], "month": DECEMBER, "filed": "2027-01-15", "sec_accession": zipped_file, "sha256": hashlib.sha256(loans(DECEMBER)).hexdigest(), "open_loans": "600", "balance_usd": "5400000",
                    "late_60_usd": "540000", "charged_off_usd": ""}
    assert (month["month"], month["balance_left_usd"], month["charged_off_usd"], month["net_loss_to_date_usd"]) == (DECEMBER, "5400000", "40000.0", "325000")
    assert {(r["form"], r["became"], r["read_on"]) for r in log} == {("ABS-EE", "read", "2027-01-20"), ("10-D", "read", "2027-01-20")}
    assert [r["month"] for r in store.starts if r["deal"] == OPEN[0]][-1] == DECEMBER                     # month 12 is a starting point


def test_a_new_month_gets_a_new_forecast_and_the_old_one_stays(place):
    before = (place.folder / "forecasts.csv").read_bytes()
    december(place)
    got = place.run()
    after = (place.folder / "forecasts.csv").read_bytes()
    assert got.forecasts == 1 and after.startswith(before)
    row = live.current(place.store()).set_index("deal").loc[OPEN[0]]
    assert (str(row.made), row.age) == ("2027-01-20", 12) and row.net == pytest.approx(325_000 / POOL, abs=1e-6)
    # On-time loans lose 0.2% of the balance by the next stretch, 30 days late 5%, 90 days late 40%, less recoveries on a year's charge-offs.
    ahead = 480 * 9_000 * 0.002 + 60 * 9_000 * 0.05 + 60 * 9_000 * 0.4 - 0.05 * (11 * 50_000 + 40_000)
    assert row.at_3 == pytest.approx(row.net + ahead / POOL * (1 + 0.75 * (row.deal_ratio / row.lender_ratio - 1)) * row.lender_ratio, abs=2e-6)


def test_the_sites_files_move_on_with_the_deal(place):
    december(place)
    place.run()
    table = place.json("deals")
    row = next(dict(zip(table["columns"], r)) for r in table["rows"] if r[0] == OPEN[0])
    assert (row["age"], row["ended"], row["loans"]) == (12, False, 900)
    assert (row["net_loss_share"], row["pool_left"], row["late_60"]) == pytest.approx((325_000 / POOL, 0.45, 0.1), abs=6e-6)
    one = place.json(f"deals/{OPEN[0]}")
    assert [one["months"][k][-1] for k in ("age", "month", "charged_off", "filed")] == [12, live.period_of(DECEMBER), 40000, "2027-01-15"] and {len(v) for v in one["months"].values()} == {12}
    assert (one["last"], one["age"], one["net_loss"], one["ahead"]["age"]) == ("December 2026", 12, 325000, 12)
    lender = place.json("lenders/toyota")
    line = next(x for x in lender["lines"] if x["deal"] == OPEN[0])
    assert line["age"][-1] == 12 and line["net"][-1] == pytest.approx(325_000 / POOL, abs=6e-6) and dict(zip(lender["columns"], lender["rows"][0]))["age"] == 12
    rows = {r["deal"]: r for r in place.json("open")["rows"]}
    assert (rows[OPEN[0]]["made"], rows[OPEN[1]]["made"]) == ("2027-01-20", "2026-12-24") and rows[OPEN[0]]["age"] == 12
    with open(place.data / "csv" / "deals.csv", encoding="utf-8", newline="") as f:
        assert next(r for r in csv.DictReader(f) if r["deal"] == OPEN[0])["months"] == "12"


def test_a_file_from_the_day_of_the_study_counts_as_new(place):
    table = json.loads((place.folder / "table.json").read_text(encoding="utf-8"))
    (place.folder / "table.json").write_text(json.dumps(table | {"made": "2027-01-15"}), encoding="utf-8")
    december(place)
    place.run()
    assert place.json(f"deals/{OPEN[0]}")["months"]["late_60"][-1] == pytest.approx(0.1)


def test_a_report_without_its_loan_file_keeps_the_last_known_share_of_late_loans(place):
    place.sec.file(OPEN[0], "10-D", dt.date(2027, 1, 15), report(DECEMBER))
    place.run()
    one, table = place.json(f"deals/{OPEN[0]}"), place.json("deals")
    row = next(dict(zip(table["columns"], r)) for r in table["rows"] if r[0] == OPEN[0])
    assert row["age"] == 12 and row["late_60"] == one["late_60"] == pytest.approx(0.1) and one["months"]["late_60"][-1] is None


def test_the_numbers_that_moved_are_registered_and_agree_with_the_charts(place):
    december(place)
    place.run()
    res = Results.load(place.registry)
    assert res.text(f"live.deal.{OPEN[0]}.net_loss_share") == "2.71%" and res.text(f"live.deal.{OPEN[0]}.months") == "12"
    assert res.text("live.checked") == "January 20, 2027" and res.value("live.data.deals_open") == 2 and res.value("live.scored") == 0
    assert not [k for k in res.entries if OPEN[1] in k]
    assert [res.value(f"live.published.{k}") for k in ("deals", "above", "above_end")] == [1, 1, 1]
    assert place.json("live") == {"checked": "2027-01-20", "since": "2026-12-24", "new_deals": [], "scored": 0, "by_months": [], "first_due": "February 2027"}


def test_running_it_again_changes_nothing(place):
    december(place)
    place.run()
    before, server = place.contents(), place.sec.server()
    got = place.run(server=server)
    assert (got.read, got.forecasts) == (0, 0) and place.contents() == before
    assert all("full-index" in url for url, _ in server.asked)


# ------------------------------------------------------------------------------- corrections and odd filings
def test_a_corrected_loan_file_replaces_the_months_balances_and_not_the_forecast(place):
    december(place)
    place.run()
    stored = (place.folder / "forecasts.csv").read_bytes()
    place.sec.file(OPEN[0], "ABS-EE/A", dt.date(2027, 1, 25), loans(DECEMBER, each=8_995.0))
    got = place.run(dt.date(2027, 1, 27))
    assert got.read == 1 and got.forecasts == 0 and (place.folder / "forecasts.csv").read_bytes() == stored
    files = [r for r in place.store().files if r["deal"] == OPEN[0] and r["month"] == DECEMBER]
    assert len(files) == 1 and files[0]["balance_usd"] == str(600 * 8_995) and sum(float(r["balance_usd"]) for r in place.store().state if r["deal"] == OPEN[0]) == 600 * 8_995


def test_a_corrected_report_replaces_its_month(place):
    december(place)
    place.run()
    place.sec.file(OPEN[0], "10-D/A", dt.date(2027, 1, 25), report(DECEMBER, total=330_000.0))
    place.run(dt.date(2027, 1, 27))
    mine = [r for r in place.store().months if r["deal"] == OPEN[0]]
    assert len(mine) == 12 and mine[-1]["net_loss_to_date_usd"] == "330000" and mine[-1]["filed"] == "2027-01-25"
    assert place.json(f"deals/{OPEN[0]}")["months"]["net"][-1] == pytest.approx(330_000 / POOL, abs=6e-6)


@pytest.mark.parametrize("what, body, reason", [
    ("ABS-EE", loans(DECEMBER, each=9_800.0), "grew"),
    ("ABS-EE", loans(DECEMBER, obligorCreditScore=None), "credit score"),
    ("ABS-EE", loans("2027-04"), "month"),
    ("10-D", report(DECEMBER, left=5_900_000.0), "grew"),
    ("10-D", report(DECEMBER, total=1_325_000.0), "net loss"),
    ("10-D", b"<SEC-HEADER></SEC-HEADER>\n<DOCUMENT>\n<TYPE>10-D\n<FILENAME>a.htm\n<TEXT>\n<html><p>Nothing to report.</p></html>\n</TEXT>\n</DOCUMENT>\n", "could not be read")])
def test_a_filing_that_cannot_be_right_is_left_out_and_named(place, what, body, reason):
    before = place.store()
    place.sec.file(OPEN[0], what, dt.date(2027, 1, 15), body)
    got = place.run()
    after = place.store()
    assert after.state == before.state and after.months == before.months and after.files == before.files and after.forecasts == before.forecasts
    assert len(got.trouble) == 1 and reason in got.trouble[0] and after.filings[-1]["became"].startswith("left out: ") and reason in after.filings[-1]["became"]


def test_a_report_and_a_loan_file_that_disagree_are_noticed(place):
    place.sec.file(OPEN[0], "ABS-EE", dt.date(2027, 1, 14), loans(DECEMBER, each=8_000.0))
    place.sec.file(OPEN[0], "10-D", dt.date(2027, 1, 15), report(DECEMBER))
    got = place.run()
    assert len(got.trouble) == 1 and "loan file" in got.trouble[0] and [r["month"] for r in place.store().months if r["deal"] == OPEN[0]][-1] == NOVEMBER


def test_an_old_month_filed_again_is_noted_and_changes_no_balances(place):
    before = place.store()
    place.sec.file(OPEN[0], "ABS-EE/A", dt.date(2027, 1, 15), loans("2026-08"))
    got = place.run()
    assert not got.trouble and place.store().state == before.state and place.store().files == before.files and place.store().filings[-1]["became"] == "an older month"


def test_a_filing_that_does_not_come_down_is_tried_again_next_week(place):
    missing, _ = december(place)
    december(place, OPEN[1])
    address = next(k for k in place.sec.files if missing in k)
    body = place.sec.files.pop(address)
    got = place.run()
    became = lambda: [r["became"] for r in place.store().filings if r["sec_accession"] == missing]
    assert len(got.waiting) == 1 and missing in got.waiting[0] and became()[0].startswith("not read yet: ")
    assert live.current(place.store()).set_index("deal").age.to_dict() == {OPEN[0]: 11, OPEN[1]: 12}
    place.sec.files[address] = body
    assert place.run(dt.date(2027, 1, 27)).read == 1 and live.current(place.store()).set_index("deal").age[OPEN[0]] == 12 and became() == ["read"]


def test_a_filing_that_did_not_come_down_is_found_again_in_the_next_quarter(place):
    december(place), december(place, OPEN[1])
    place.run()
    late = place.sec.file(OPEN[0], "ABS-EE", dt.date(2027, 3, 29), loans("2027-01"))
    address = next(k for k in place.sec.files if late in k)
    body = place.sec.files.pop(address)
    place.sec.file(OPEN[1], "ABS-EE", dt.date(2027, 4, 14), loans("2027-01"))
    assert place.run(dt.date(2027, 4, 15)).waiting
    place.sec.files[address] = body
    assert place.run(dt.date(2027, 4, 22)).read == 1


def test_a_filing_that_never_comes_down_is_given_up(place):
    december(place)
    lost = place.sec.file(OPEN[1], "ABS-EE", dt.date(2027, 1, 15), loans(DECEMBER))
    place.sec.files.pop(next(k for k in place.sec.files if lost in k))
    assert place.run().waiting and place.run(dt.date(2027, 2, 20)).waiting and not place.run(dt.date(2027, 4, 20)).waiting


def test_what_was_left_out_can_be_read_again_after_the_reason_is_fixed(place, monkeypatch):
    place.sec.file(OPEN[0], "ABS-EE", dt.date(2027, 1, 15), loans(DECEMBER, each=9_800.0))
    assert place.run().trouble and not place.run().read
    monkeypatch.setattr(update, "GREW", 1.2)
    assert place.run().read == 0 and place.run(again=True).read == 1
    assert [r["became"] for r in place.store().filings if r["filed"] == "2027-01-15"] == ["read"]


@pytest.mark.parametrize("server", [Server({}), None])
def test_nothing_is_written_when_the_sec_does_not_answer(place, server):
    december(place), december(place, OPEN[1])
    if server is None:                                        # the index is there and none of the filings are
        server = place.sec.server()
        server.files = {k: v for k, v in server.files.items() if k.endswith("form.idx")}
    before = place.contents()
    with pytest.raises(update.NoAnswer, match="laptop"):
        place.run(server=server)
    assert place.contents() == before


# ------------------------------------------------------------------------------- the SEC's list of filings
NEW_YEAR, NEW_LIST = dt.date(2027, 1, 2), "edgar/full-index/2027/QTR1/form.idx"
TOP = ("Description:           Master Index of EDGAR Dissemination Feed by Form Type\nLast Data Received:    January 1, 2027\n\n\n\n\n"
       f"Form Type   Company Name{' ' * 50}CIK         Date Filed  File Name\n{'-' * 141}\n")


def first_saturday(place, new_list: bytes | None):
    """January 2: one filing in last year's list is still to be read, and `new_list` is what there is for the new year."""
    place.sec.file(OPEN[0], "ABS-EE/A", dt.date(2026, 12, 30), loans(NOVEMBER, each=9_366.0))
    server = place.sec.server()
    del server.files[NEW_LIST]
    if new_list is not None:
        server.files[NEW_LIST] = new_list
    got = place.run(NEW_YEAR, server=server)
    assert sum(NEW_LIST in url for url, _ in server.asked) == 1
    return got


def test_a_web_page_in_place_of_the_list_stops_the_run(place):
    """It comes with a 200, so the missing heading is all that gives it away."""
    before = place.contents()
    with pytest.raises(update.NoAnswer, match=r'2027/QTR1/form\.idx .*"Form Type / Company Name".*"SEC\.gov \| Maintenance Back soon\.".*laptop'):
        first_saturday(place, b"<html><head><title>SEC.gov | Maintenance</title></head><body><p>Back soon.</p></body></html>")
    assert place.contents() == before


def test_a_real_list_with_no_car_loan_filings_passes(place):
    """A new quarter's list can be up before any deal has filed in it."""
    others = "".join(f"{form:<17}{name:<62}{cik:<12}2027-01-01  edgar/data/{cik}/{cik:010d}-27-000001.txt         \n" for form, name, cik in (("10-K", "SOME BAKERY INC", 21), ("8-K", "A SHIPPING CO", 22)))
    got = first_saturday(place, (TOP + others).encode())
    assert (got.read, got.trouble, got.waiting) == (1, [], []) and place.json("live")["checked"] == "2027-01-02"


def test_a_list_that_is_not_up_yet_is_skipped_when_the_quarter_is_new(place):
    got = first_saturday(place, None)
    assert (got.read, got.trouble, got.waiting) == (1, [], []) and place.json("live")["checked"] == "2027-01-02"


def test_a_list_still_missing_a_week_into_the_quarter_stops_the_run(place):
    before, server = place.contents(), place.sec.server()
    del server.files[NEW_LIST]
    with pytest.raises(update.NoAnswer, match="no index at .*2027/QTR1.*laptop"):
        place.run(dt.date(2027, 1, 9), server=server)
    assert place.contents() == before


def test_a_run_that_stops_half_way_starts_over(place):
    december(place)
    page = place.data / "deals" / f"{OPEN[0]}.json"
    held = page.read_bytes()
    page.unlink()
    with pytest.raises(FileNotFoundError):
        place.run()
    page.write_bytes(held)
    assert place.run().read == 2 and place.json(f"deals/{OPEN[0]}")["age"] == 12


# -------------------------------------------------------------------------- deals that end, deals that start
def test_a_deal_whose_pool_is_gone_has_ended(place):
    place.sec.file(OPEN[0], "10-D", dt.date(2027, 1, 15), report(DECEMBER, left=0.0))
    place.run()
    assert {r["deal"]: r["ended"] for r in place.store().deals}[OPEN[0]] == "True"
    one = place.json(f"deals/{OPEN[0]}")
    assert one["ended"] is True and one["ahead"] is None and [r["deal"] for r in place.json("open")["rows"]] == [OPEN[1]]
    assert Results.load(place.registry).value("live.data.deals_open") == 1


@pytest.mark.parametrize("filed", [True, False])
def test_a_deal_that_goes_quiet_has_ended_unless_a_filing_of_its_own_is_waiting(place, filed):
    for month, day in ((DECEMBER, dt.date(2027, 1, 15)), ("2027-01", dt.date(2027, 2, 15)), ("2027-02", dt.date(2027, 3, 15))):
        n = live.period_of(month) - live.period_of(NOVEMBER)
        place.sec.file(OPEN[1], "ABS-EE", day, loans(month, each=9_000.0 - 100 * n)), place.sec.file(OPEN[1], "10-D", day, report(month, left=600 * (9_000.0 - 100 * n), total=300_000 + 25_000 * n))
    if filed:
        lost = place.sec.file(OPEN[0], "ABS-EE", dt.date(2027, 3, 1), loans("2027-01"))
        place.sec.files.pop(next(k for k in place.sec.files if lost in k))
    assert len(place.run(dt.date(2027, 3, 16)).waiting) == filed
    assert {r["deal"]: r["ended"] for r in place.store().deals} == {OPEN[0]: str(not filed), OPEN[1]: "False", "toyota-2023-a": "True"}


def test_a_deal_sold_since_the_study_is_named(place):
    place.sec.file("toyota-2027-a", "ABS-EE", dt.date(2027, 1, 12), loans(DECEMBER), "Toyota Auto Receivables 2027-A Owner Trust")
    place.run()
    assert place.json("live")["new_deals"] == ["Toyota 2027-A"] and not [r for r in place.store().filings if r["deal"] == "toyota-2027-a"]


# ------------------------------------------------------------------------------------- the running score
def test_forecasts_are_scored_as_their_months_arrive(place):
    for month, day in ((DECEMBER, dt.date(2027, 1, 15)), ("2027-01", dt.date(2027, 2, 15)), ("2027-02", dt.date(2027, 3, 15))):
        n = live.period_of(month) - live.period_of(NOVEMBER)
        for deal in OPEN:
            place.sec.file(deal, "ABS-EE", day, loans(month, each=9_000.0 - 100 * n)), place.sec.file(deal, "10-D", day, report(month, left=600 * (9_000.0 - 100 * n), total=300_000 + 25_000 * n))
    first = live.current(place.store()).set_index("deal")
    place.run(dt.date(2027, 3, 20))
    res, page = Results.load(place.registry), place.json("live")
    miss = np.mean([abs(first.at_3[d] - 375_000 / POOL) for d in OPEN])
    assert res.value("live.month3.scored") == 2 and res.value("live.month3.miss") == pytest.approx(miss, abs=1e-6) and page["scored"] == 2 and page["by_months"] == [3]
