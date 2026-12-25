"""The committed pages' own facts: the case studies quote what their charts draw, and every deal has one place on the site."""
from __future__ import annotations

import json

import pytest

from alf import config, pagedata
from alf.cases import CASES
from alf.results import load_all

DATA = config.SITE_SRC / "data"


def deal(name: str) -> dict:
    return json.loads((DATA / "deals" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES)
def test_a_case_study_quotes_what_its_charts_draw(case):
    res, d = load_all(), deal(CASES[case])
    of = lambda key: res.value(f"case.{case}.{key}")
    for age in (3, 12, 24, 36):
        assert of(f"month{age}") == pytest.approx(d["months"]["net"][d["months"]["age"].index(age)], abs=1e-5)
    assert of("charged_off") == pytest.approx(d["hundred"]["charged_off"][-1], abs=1e-4) and of("gone") == pytest.approx(d["hundred"]["gone"][-1], abs=1e-4)
    returns = d["bands"]["return"]
    drawn = [v for v in returns[:-1] if v is not None]
    assert of("return") == pytest.approx(returns[-1], abs=1e-5) and of("best_return") == pytest.approx(max(drawn), abs=1e-5) and of("top_return") == pytest.approx(drawn[-1], abs=1e-5)
    assert of("last_month") == d["months"]["month"][-1]


def test_the_published_curve_on_the_santander_page_is_the_one_drawn():
    d, res = deal(CASES["santander"]), load_all()
    for age in (12, 24, 36):
        assert res.value(f"case.santander.published{age}") == pytest.approx(d["curves"]["a"][age], abs=1e-5)


def test_every_deal_is_on_one_lender_page_and_every_page_has_a_template():
    pages = pagedata.pages(DATA)
    names = [p.name for p in pages]
    assert len(names) == len(set(names)) and all((config.SITE_SRC / "templates" / p.template).exists() for p in pages)
    listed = [d["deal"] for p in pages if p.name.startswith("lender-") for d in p.context["deals"]]
    everywhere = [row[0] for row in json.loads((DATA / "deals.json").read_text(encoding="utf-8"))["rows"]]
    assert sorted(listed) == sorted(everywhere) and len(listed) == load_all().value("data.deals")
    assert all((DATA / "deals" / f"{d}.json").exists() for d in everywhere)
