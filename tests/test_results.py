"""The registry that every published number comes from."""
import pytest

from alf import config, results as R


def test_numbers_print_the_way_a_browser_prints_them():
    assert R.fmt_pct(0.1225, 1) == "12.3%" and R.fmt_pct(-0.00001, 1) == "0.0%" and R.fmt_int(41259.0) == "41,259"
    assert R.fmt_usd(-2169022.895) == "-$2,169,022.90" and R.fmt_points(0.0525) == "5.3 points"
    assert R.fmt_signed(0.0007) == "+0.07 points" and R.fmt_signed(-0.00004) == "-0.004 points" and R.fmt_signed(0.0) == "+0.00 points"


@pytest.mark.parametrize("value, text", [(214_102_665.17, "$214.1 million"), (999_960_000, "$1.0 billion"), (1.24e12, "$1.2 trillion"), (-3.5e6, "-$3.5 million"), (950, "$950")])
def test_large_amounts_in_words(value, text):
    assert R.fmt_big(value) == text


def test_a_key_cannot_hold_two_values(tmp_path):
    r = R.Results(tmp_path / "r.json")
    r.add("a.b", 1, "1", "here")
    r.add("a.b", 1, "1", "here")
    with pytest.raises(ValueError, match="registered twice"):
        r.add("a.b", 2, "2", "here")
    with pytest.raises(ValueError, match="missing value"):
        r.add("a.c", float("nan"), "", "here")
    with pytest.raises(KeyError):
        r.text("a.d")


def test_the_study_and_the_weekly_numbers_never_share_a_key(tmp_path):
    study, live = R.Results(tmp_path / "s.json"), R.Results(tmp_path / "l.json")
    study.add("x.y", 0.5, "50.0%", "f")
    live.add("live.z", 2, "2", "g")
    study.save(), live.save()
    both = R.load_all(study.path, live.path)
    assert both.text("x.y") == "50.0%" and "| `live.z` | 2 | 2 | `g` |" in both.to_markdown()
    with pytest.raises(ValueError):
        both.save()
    live.add("x.y", 1, "1", "g")
    live.save()
    with pytest.raises(ValueError, match="both registries"):
        R.load_all(study.path, live.path)


def registry(tmp_path):
    r = R.Results(tmp_path / "r.json")
    for i, deal in enumerate(("ally-2017-1", "ford-2018-a", "ford-2018-b", "toyota-2020-a")):
        r.add(f"deal.{deal}.loans", 1000 + i, f"1,00{i}", "overview.each_deal", "loans at cutoff")
        if i != 2:
            r.add(f"deal.{deal}.score", 700 + i, f"{700 + i}", "overview.each_deal", "average credit score")
    r.add("pricing.all.return", 0.0773, "7.7%", "pricing.run", "yearly return after losses")
    return r


def test_the_weekly_job_can_have_a_newer_value_for_a_number_of_the_study(tmp_path):
    res = R.Results(tmp_path / "r.json")
    res.add("deal.x-2025-1.months", 9, "9", "study"), res.add("deal.y-2025-1.months", 5, "5", "study"), res.add("live.deal.x-2025-1.months", 10, "10", "update")
    assert res.newest("deal.x-2025-1.months") == "live.deal.x-2025-1.months" and res.newest("deal.y-2025-1.months") == "deal.y-2025-1.months"


def test_numbers_that_repeat_for_every_deal_share_one_table(tmp_path):
    lines = registry(tmp_path).to_markdown().splitlines()
    top = lines.index("| `deal.` | `.loans` | `.score` |")
    assert lines[top + 2:top + 6] == ["| ally-2017-1 | 1,000 | 700 |", "| ford-2018-a | 1,001 | 701 |", "| ford-2018-b | 1,002 |  |", "| toyota-2020-a | 1,003 | 703 |"]
    assert lines.count("- `.loans`: loans at cutoff, from `overview.each_deal`") == 1


def test_a_number_on_its_own_keeps_its_exact_value_and_its_source(tmp_path):
    assert "| `pricing.all.return` | 7.7% | 0.0773 | `pricing.run` | yearly return after losses |" in registry(tmp_path).to_markdown()


def test_a_column_that_means_different_things_is_written_out(tmp_path):
    r = registry(tmp_path)
    for name, note in (("a", "published number"), ("b", "corrected number"), ("c", "recent record"), ("d", "loan model")):
        r.add(f"foresight.24.{name}.error", 0.01, "1.00 points", "foresight.compare", note)
    assert "| `foresight.24.c.error` | 1.00 points | 0.01 | `foresight.compare` | recent record |" in r.to_markdown()


def test_rate_bands_run_from_low_to_high():
    names = ["10%_to_12%", "28%_and_up", "4%_to_6%", "under_4%"]
    assert sorted(names, key=R.in_order) == ["under_4%", "4%_to_6%", "10%_to_12%", "28%_and_up"]


def test_the_list_of_results_is_the_registry_and_github_can_draw_it():
    page = R.config.RESULTS_MD
    assert page.read_text(encoding="utf-8") == R.load_all().to_markdown(), "RESULTS.md is not what the registry holds: run python -m alf results"
    assert page.stat().st_size < 500_000, "GitHub shows a Markdown file over 512 KB as plain text"


def test_the_page_opens_with_what_each_family_of_numbers_is(tmp_path):
    page = registry(tmp_path).to_markdown()
    assert "- [deal](#deal): every deal. 7 numbers." in page and "- [pricing](#pricing): returns after losses. 1 number." in page
    assert {key.split(".")[0] for key in R.load_all().entries} <= set(R.ABOUT)


def read_back(page: str) -> dict[str, str]:
    """Every key and its text, read from the page the way a person would."""
    out, head, columns = {}, None, []
    for line in page.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")] if line.startswith("|") else None
        if cells is None:
            head = None
        elif cells[0].startswith("`") and cells[0].endswith(".`"):
            head, columns = cells[0].strip("`"), [c.strip("`") for c in cells[1:]]
        elif head and not cells[0].startswith("---"):
            out.update({f"{head}{cells[0]}{c}": text for c, text in zip(columns, cells[1:]) if text})
        elif cells[0].startswith("`"):
            out[cells[0].strip("`")] = cells[1]
    return out


def test_no_number_is_lost_on_the_page():
    kept = {key: e["text"] for key, e in R.load_all().entries.items()}
    page = read_back(R.config.RESULTS_MD.read_text(encoding="utf-8"))
    assert {k: (v, page.get(k)) for k, v in kept.items() if page.get(k) != v} == {} and set(page) == set(kept)


def test_a_file_another_program_holds_for_a_moment_is_written_on_a_later_try(tmp_path, monkeypatch):
    path, tries, real = tmp_path / "a.json", [], type(tmp_path).write_text

    def held(self, *a, **k):
        tries.append(1)
        if len(tries) < 3:
            raise OSError(22, "Invalid argument")
        return real(self, *a, **k)
    monkeypatch.setattr(type(tmp_path), "write_text", held)
    config.save_text(path, "one\n", wait=0.001)
    assert len(tries) == 3 and path.read_bytes() == b"one\n"
    monkeypatch.setattr(type(tmp_path), "write_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError(22, "Invalid argument")))
    with pytest.raises(OSError):
        config.save_text(path, "two\n", wait=0.001)
