"""The site refuses what it should: loose numbers, claims without backing, dead links, small groups, and
charts that disagree with the registry. And the figures the pages take from the tables."""
from __future__ import annotations

import datetime as dt
import json
import re

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from PIL import Image

from alf import config, crosscheck, cubes, overview, pagedata, sitebuild, sitedata
from alf.ingest import deal_months as D, rules as R
from alf.results import Results
from alf.sitebuild import Page, SiteError


@pytest.fixture
def res(tmp_path) -> Results:
    r = Results(tmp_path / "results.json")
    r.add("pricing.all.return", 0.108, "10.8%", "test")
    r.add("data.deals", 4, "4", "test"), r.add("data.good", 3, "3", "test"), r.add("data.none", 0, "0", "test")
    return r


# ------------------------------------------------------------------------------ numbers and words
def test_a_number_nobody_registered_stops_the_page(res):
    bad = sitebuild.check_html("<p>Loans returned 11.2% a year.</p>", res)
    assert len(bad) == 1 and "11.2%" in bad[0]


def test_a_registered_number_passes_only_with_the_registered_text(res):
    assert sitebuild.check_html(f"<p>Loans returned {sitebuild.number_span(res, 'pricing.all.return')} a year.</p>", res) == []
    assert sitebuild.check_html('<p><span class="n" data-k="pricing.all.return">11.8%</span></p>', res)
    assert sitebuild.check_html('<p><span class="n" data-k="pricing.gone">1.0%</span></p>', res)


@pytest.mark.parametrize("text", ["Exeter 2022-1 was sold in February 2022.", "Form 10-D, Exhibit 99", "charged off within 24 months", "a 2-year Treasury note", '<span class="example">$10,000 at 19%</span>'])
def test_names_dates_and_definitions_are_not_results(res, text):
    assert sitebuild.check_html(f"<p>{text}</p>", res) == []


def test_words_the_plan_rules_out_are_caught(res):
    assert sitebuild.style_problems("<p>A predatory rate \u2014 of course.</p>") == ["em dash: '\u2014'", "loaded word: 'predatory'"]
    assert sitebuild.style_problems("<p>Losses ran above the lender's published assumption.</p>") == []


def test_a_page_can_ask_for_the_newest_value_of_a_number(res, tmp_path):
    res.add("live.data.deals", 5, "5", "update")
    env = sitebuild.environment(res, tmp_path)
    shown = env.from_string("<p>{{ r('data.deals') }} then, {{ now('data.deals') }} by now, {{ now('data.good') }} good</p>").render()
    assert re.sub(r"<[^>]+>", "", shown) == "4 then, 5 by now, 3 good" and sitebuild.check_html(shown, res) == []


def test_a_claim_in_words_needs_the_numbers_behind_it():
    assert sitebuild.holds(True, "losses came in lower") == ""
    with pytest.raises(SiteError, match="losses came in lower"):
        sitebuild.holds(False, "losses came in lower")


def test_a_count_reads_like_a_sentence(res):
    plain = lambda key: re.sub(r"<[^>]+>", "", str(sitebuild.count_span(res, key, "data.deals")))
    assert plain("data.deals") == "all 4" and plain("data.good") == "3 of the 4" and plain("data.none") == "none of the 4"


# ----------------------------------------------------------------------------------- a whole build
@pytest.fixture
def small_site(tmp_path):
    src = tmp_path / "site"
    (src / "templates").mkdir(parents=True), (src / "assets").mkdir(), (src / "data").mkdir()
    (src / "assets" / "site.css").write_text("p { margin: 0 }", encoding="utf-8")
    page = lambda body: (src / "templates" / "index.html").write_text(f"<!doctype html><title>{{{{ title }}}}</title>{body}", encoding="utf-8")
    return src, page


def test_a_build_writes_the_pages_or_nothing(small_site, res, tmp_path):
    src, page = small_site
    out, go = tmp_path / "_site", lambda: sitebuild.build(res, src, tmp_path / "_site", only=[Page("index.html", "Home")], check_data=False, log=lambda _: None)
    page("<p>It returned {{ r('pricing.all.return') }}.</p>")
    assert go() == ["index.html"] and "10.8%" in (out / "index.html").read_text(encoding="utf-8") and (out / "assets" / "site.css").exists()
    before = (out / "index.html").read_text(encoding="utf-8")
    for body, why in (("<p>It returned 10.9%.</p>", "10.9%"), ('<a href="lost.html">Lost</a>', "lost.html"), ("<p>{{ holds(v('pricing.all.return') > 0.2, 'returns were high') }}</p>", "returns were high")):
        page(body)
        with pytest.raises(SiteError, match=why):
            go()
        assert (out / "index.html").read_text(encoding="utf-8") == before


def test_a_missing_picture_stops_the_build_and_a_good_one_is_copied(small_site, res, tmp_path, monkeypatch):
    src, page = small_site
    shot = tmp_path / "excel.png"
    Image.new("RGB", (8, 6), "#fff").save(shot)
    monkeypatch.setattr(pagedata, "PICTURES", {"excel": shot})
    assert pagedata.pictures() == {"excel": {"src": "pictures/excel.png", "width": 8, "height": 6}}
    go = lambda: sitebuild.build(res, src, tmp_path / "_site", only=[Page("index.html", "Home")], check_data=False, log=lambda _: None)
    page('<img src="pictures/excel.png" alt="A deal">')
    go()
    assert (tmp_path / "_site" / "pictures" / "excel.png").read_bytes() == shot.read_bytes()
    for body, why in (('<img src="pictures/gone.png" alt="A deal">', "gone.png"), ('<img src="pictures/excel.png">', "alt")):
        page(body)
        with pytest.raises(SiteError, match=why):
            go()


def test_dates_are_written_out():
    assert sitebuild.in_words("2026-12-04") == sitebuild.in_words(dt.date(2026, 12, 4)) == "December 4, 2026"


# ------------------------------------------------------------------------------------ chart files
def test_a_group_under_thirty_loans_is_found_wherever_it_hides(tmp_path):
    save = lambda name, what: (tmp_path / name).write_text(json.dumps(what), encoding="utf-8")
    save("good.json", {"cells": [{"loans": [30, None, 0, 4500]}], "loans": 31})
    assert sitedata.small_groups(tmp_path) == []
    save("bad.json", {"cells": {"2022|3": {"loans": [500, 12]}}})
    assert sitedata.small_groups(tmp_path) == ["bad.json.cells.2022|3.loans"]


def test_plain_values_only():
    assert sitedata.tidy({"a": float("nan"), "b": 0.1234567, "c": 1234567.8, "d": [dt.date(2024, 1, 2)]}) == {"a": None, "b": 0.1234567, "c": 1234568, "d": ["2024-01-02"]}


# ---------------------------------------------------------------------- what is read off the tables
@pytest.fixture
def late(tmp_path, monkeypatch):
    """Two months of one deal, in balances by score band and days late."""
    monkeypatch.setattr(cubes, "OUT", tmp_path)
    (tmp_path / "late").mkdir()
    prime, low = crosscheck.PRIME, 0
    rows = [(0, prime, 0, 100, 9_000_00), (1, prime, 0, 90, 8_000_00), (1, prime, 3, 10, 2_000_00), (1, low, 1, 50, 3_000_00), (1, low, 2, 30, 1_000_00), (1, low, 4, 40, 1_000_00), (1, -1, 0, 60, 5_000_00), (1, low, -1, 0, 0)]
    pd.DataFrame(rows, columns=["month", "score_band", "bucket", "loans", "balance"]).to_parquet(tmp_path / "late" / "deal-2024-1.parquet")
    monkeypatch.setattr(R, "notes_of", lambda deal: {"first_period": 2024 * 12})
    return tmp_path


def test_late_loans_are_a_share_of_the_balance_still_open(late):
    got = overview.late_share("deal-2024-1")
    assert got.late_60.tolist() == [0.0, pytest.approx(3 / 20)]


def test_a_month_whose_file_leaves_days_late_empty_is_unknown_and_not_zero(tmp_path, monkeypatch):
    """Carvana 2020-P1's second file gives no loan a value. A month with nobody late, between two with late loans, is that."""
    monkeypatch.setattr(cubes, "OUT", tmp_path), (tmp_path / "late").mkdir()
    rows = [(0, 0, 100, 1000), (1, 0, 90, 900), (1, 3, 10, 100), (2, 0, 95, 950), (3, 0, 80, 800), (3, 1, 10, 100), (4, 0, 50, 500)]
    pd.DataFrame(rows, columns=["month", "bucket", "loans", "balance"]).to_parquet(tmp_path / "late" / "deal-2024-1.parquet")
    got = overview.late_share("deal-2024-1").late_60
    assert got.isna().tolist() == [False, False, True, False, False] and got[1] == pytest.approx(0.1) and got[4] == 0.0


@pytest.mark.parametrize("reported, want", [(1, (2, "January 2024", 0.0)), (2, (3, "February 2024", 0.25)), (3, (4, "March 2024", 0.5)), (4, (5, "April 2024", 0.5))])
def test_a_deal_stands_where_its_last_report_left_it(tmp_path, monkeypatch, reported, want):
    """Loan files can come out a month before the report, and a last report can come without a loan file."""
    monkeypatch.setattr(cubes, "OUT", tmp_path), monkeypatch.setattr(D, "DEAL_MONTHS", tmp_path / "reports")
    (tmp_path / "late").mkdir(), (tmp_path / "reports").mkdir()
    rows = [(month, 5, bucket, 100, cents) for month, on_time, late in ((0, 900, 0), (1, 800, 0), (2, 600, 200), (3, 300, 300)) for bucket, cents in ((0, on_time), (4, late))]
    pd.DataFrame(rows, columns=["month", "score_band", "bucket", "loans", "balance"]).to_parquet(tmp_path / "late" / "deal-2024-1.parquet")
    pd.DataFrame({"period": [2024 * 12 + m for m in range(reported)]}).to_parquet(tmp_path / "reports" / "deal-2024-1.parquet")
    got = overview.at_last_report({"deal": "deal-2024-1", "first_period": 2024 * 12, "first_months": 2})
    assert (got["age"], got["last"]) == want[:2] and got["late_60"] == pytest.approx(want[2])


def test_deals_whose_lenders_notes_were_read_are_counted_once(tmp_path):
    res = Results(tmp_path / "r.json")
    overview.notes_read(res, tmp_path / "none.parquet")
    assert not res.entries                                                                      # the notes are not needed for any result
    pd.DataFrame({"deal": ["a", "a", "b"], "text": ["1", "2", "3"]}).to_parquet(tmp_path / "notes.parquet")
    overview.notes_read(res, tmp_path / "notes.parquet")
    assert res.text("data.notes_read") == "2"


def test_the_download_counts_packed_files_only_because_the_rest_have_no_packed_size():
    files = pd.DataFrame({"how": ["zip", "zip", "xml", "text"], "fetched_bytes": [3, 4, 100, 50]})
    assert overview.packed(files) == 7


def test_changes_to_the_plan_are_counted_from_its_own_table(tmp_path):
    res = Results(tmp_path / "r.json")
    overview.changes(res, "## Amendment log\n\n| # | Date | Change | When | Why |\n|---|---|---|---|---|\n| 1 | Dec 24, 2026 | A | Before results | B |\n| 2 | Dec 24, 2026 | A | After a trial run on 64 deals, before the full result | B |\n| 3 | Dec 24, 2026 | A | After the full result | B |\n")
    assert (res.value("plan.changes"), res.value("plan.changes_after"), res.value("plan.changes_trial"), res.value("plan.changes_full")) == (3, 2, 1, 1)


def test_a_deal_left_out_says_which_check_it_failed(tmp_path):
    res = Results(tmp_path / "r.json")
    deals = pd.DataFrame([{"deal": "exeter-2024-1", "lender": "exeter", "lender_name": "Exeter"}])
    checks = [{"deal": "exeter-2024-1", "passes": False, "loans_pass": False, "loans_ours": 900, "loans_theirs": 1000, "charge_offs_pass": True, "net_loss_pass": None}, {"deal": "not-loaded", "passes": False}]
    got = overview.left_out(res, deals, checks)
    assert [(g["name"], [f["check"] for f in g["failed"]]) for g in got] == [("Exeter 2024-1", ["Number of loans"])]
    assert res.text("left_out.exeter-2024-1.loans.theirs") == "1,000"


def test_the_settings_the_pages_cite_are_the_ones_the_code_uses(tmp_path):
    res = Results(tmp_path / "r.json")
    overview.rules(res)
    assert res.value("rule.min_group") == config.MIN_GROUP == 30 and res.value("rule.shown_from") == sitedata.SHOWN_FROM and res.value("rule.band_loans") == config.MIN_BAND_LOANS
