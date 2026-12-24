"""The registry that every published number comes from."""
import pytest

from alf import results as R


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
