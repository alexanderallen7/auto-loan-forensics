"""README.md and the validation report: every number comes from the registry, and the files on disk are what the templates make."""
from __future__ import annotations

import pytest

from alf import config, papers as P, sitebuild
from alf.results import Results, load_all


@pytest.fixture
def res(tmp_path) -> Results:
    res = Results(tmp_path / "r.json")
    res.add("a.deals", 501, "501", "here"), res.add("a.share", 0.078, "7.8%", "here")
    return res


def made(tmp_path, res, text: str) -> str:
    (tmp_path / "t.md").write_text(text, encoding="utf-8")
    return P.render(tmp_path / "t.md", res)


def test_a_registered_number_is_printed_as_registered(tmp_path, res):
    assert made(tmp_path, res, "# Loans\n\n{{ r('a.deals') }} deals returned {{ r('a.share') }} a year.\n") == "# Loans\n\n501 deals returned 7.8% a year.\n"


def test_a_number_typed_by_hand_is_refused_even_if_it_is_registered(tmp_path, res):
    with pytest.raises(sitebuild.SiteError, match="501"):
        made(tmp_path, res, "501 deals.\n")


def test_headings_lists_dates_and_cited_numbers_may_be_typed(tmp_path, res):
    text = "## 2. Data\n\n1. Since January 20, 2017.\n2. Banks with over {{ cited('$30 billion') }}, per [SR 26-2](https://example.com/sr2602.htm).\n\n```\npython 3.11\n```\n"
    assert made(tmp_path, res, text).startswith("## 2. Data\n\n1. Since January 20, 2017.\n2. Banks with over $30 billion, per [SR 26-2]")


def test_a_claim_the_numbers_do_not_back_stops_the_build(tmp_path, res):
    with pytest.raises(sitebuild.SiteError, match="most deals fail"):
        made(tmp_path, res, "{{ holds(v('a.deals') < 10, 'most deals fail') }}\n")


def test_banned_words_and_missing_files_are_refused(tmp_path, res):
    with pytest.raises(sitebuild.SiteError, match="em dash"):
        made(tmp_path, res, "Loans \u2014 all of them.\n")
    with pytest.raises(sitebuild.SiteError, match="nowhere.md"):
        P.check(made(tmp_path, res, "[A page](nowhere.md)\n"), config.ROOT)


def two_papers(tmp_path, monkeypatch, second: str) -> None:
    (tmp_path / "docs").mkdir(), (tmp_path / "t").mkdir()
    (tmp_path / "t" / "a.md").write_text("[The report](docs/b.md)\n", encoding="utf-8"), (tmp_path / "t" / "b.md").write_text(second, encoding="utf-8")
    monkeypatch.setattr(P, "PAPERS", {tmp_path / "a.md": tmp_path / "t" / "a.md", tmp_path / "docs" / "b.md": tmp_path / "t" / "b.md"})


def test_papers_that_link_to_each_other_can_be_written_for_the_first_time(tmp_path, monkeypatch, res):
    two_papers(tmp_path, monkeypatch, "[Back](../a.md)\n")
    P.build(res, log=lambda line: None)
    assert (tmp_path / "a.md").exists() and (tmp_path / "docs" / "b.md").exists()


def test_no_paper_is_written_unless_all_of_them_pass(tmp_path, monkeypatch, res):
    two_papers(tmp_path, monkeypatch, "501 deals.\n")
    with pytest.raises(sitebuild.SiteError, match="501"):
        P.build(res, log=lambda line: None)
    assert not (tmp_path / "a.md").exists()


@pytest.mark.parametrize("paper", P.PAPERS, ids=lambda p: p.name)
def test_the_file_on_disk_is_what_the_template_and_the_registry_make(paper):
    text = P.render(P.PAPERS[paper], load_all())
    assert paper.read_text(encoding="utf-8") == text, f"{paper.name} is out of date: run python -m alf papers"
    P.check(text, paper.parent)


def test_the_validation_report_is_four_pages_at_most():
    """About 560 words fit on a printed page beside its tables. Printed on letter paper it came to four."""
    assert P.words((config.ROOT / "docs" / "model_validation.md").read_text(encoding="utf-8")) <= P.LONGEST


def test_the_bars_and_rules_of_a_table_are_not_words():
    assert P.words("## 5. Results\n\n| Model | AUC |\n|---|---|\n| Boosting | 0.811 |\n") == 6
