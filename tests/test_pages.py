"""The committed pages' own facts: the case studies quote what their charts draw, and every deal has one place on the site."""
from __future__ import annotations

import json

import pytest
from jinja2 import Environment, FileSystemLoader

from alf import config, pagedata
from alf.cases import CASES
from alf.results import fmt_num, fmt_pct, load_all, slug
from alf.sitebuild import SiteError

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
    dollar = lambda x: pytest.approx(x, abs=1)                   # the deal's file keeps whole dollars
    assert of("late_loans") == d["helped"]["late_loans"] and of("late_paid") == dollar(d["helped"]["late"]) and (case != "exeter" or of("fees") == dollar(d["helped"]["fees"]) and of("fees") > 1e6)


def test_the_corrected_number_covers_the_same_stretch_as_the_number_beside_it():
    """Santander published one loss for the life of the loans and a lower one up to the day it expected to buy back the rest. The page
    sets the corrected number against the first."""
    res = load_all()
    assert res.value("case.santander.corrected") == pytest.approx(res.value("deal.santander-drive-2022-1.published_life") * res.value("case.santander.factor"), rel=1e-9)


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


def test_a_missing_loss_assumption_is_explained():
    """A lender has to publish one only if it kept the bottom slice. The page says so for every deal without one."""
    pages = {p.name: p.context for p in pagedata.pages(DATA) if p.name.startswith("lender-")}
    assert pages["lender-ally.html"]["unpublished"] == 20 and pages["lender-ally.html"]["published"] == []
    assert pages["lender-carmax.html"]["unpublished"] == 0 and 0 < pages["lender-exeter.html"]["unpublished"] < len(pages["lender-exeter.html"]["deals"])
    assert sum(c["unpublished"] for c in pages.values()) == sum(deal(d["deal"])["published"] is None for c in pages.values() for d in c["deals"])


def test_a_deal_with_no_number_and_no_reason_stops_the_build(monkeypatch):
    real = pagedata.read_json
    monkeypatch.setattr(pagedata, "read_json", lambda path: {**real(path), "keeps": "none stated"} if path.name == "ally-2017-1.json" else real(path))
    with pytest.raises(SiteError, match="ally-2017-1"):
        pagedata.pages(DATA)


def shown() -> list[tuple[str, float]]:
    """Every number the site's scripts print that RESULTS.md also holds: its key there, and its value in the data file."""
    read = lambda name: json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))
    rates, deals, lenders = read("rates"), read("deals"), read("lenders")
    out = [(f"pricing.all.{k}", rates["all"][k]) for k in ("charged", "return", "after_fee", "treasury", "loss_share")]
    out += [(f"pricing.{cut}.{slug(r['group'])}.{k}", r[k]) for cut, rows in rates["cuts"].items() for r in rows for k in ("charged", "return", "return_low", "return_high", "after_fee", "treasury", "loss_share")]
    out += [(f"pricing.{grid}.{slug(a)}.{slug(b)}.{name}", rates[grid][k][i][j]) for grid in ("score_by_rate", "lender_by_rate") for i, a in enumerate(rates[grid]["rows"]) for j, b in enumerate(rates[grid]["columns"])
            for k, name in (("return", "return"), ("loss", "loss"))]
    rows = [dict(zip(deals["columns"], r)) for r in deals["rows"]]
    out += [(f"deal.{r['deal']}.{k}", r[k]) for r in rows for k in ("score", "rate", "published_life", "net_loss_share", "pool_left", "late_60")]
    out += [(f"lender.{r['lender']}.{k}", r[k]) for r in lenders for k in ("score", "rate", "ltv", "used_share", "subsidized_share", "no_score_share", "net_loss_share")]
    return [(key, value) for key, value in out if value is not None]


def test_a_number_the_scripts_print_reads_as_it_does_in_results():
    """A figure cut to a few decimals and then rounded again can land on the other side: 4.4496% became 4.45% and then 4.5%."""
    res, wrong, seen = load_all(), [], 0
    for key, value in shown():
        if key not in res.entries:
            continue
        text = res.text(key)
        places = len(text.split(".")[1].split("%")[0].split(" ")[0]) if "." in text else 0
        got = fmt_pct(value, places) if text.endswith("%") else fmt_num(value, places)
        seen += 1
        wrong += [f"{key}: {text} in RESULTS.md, {got} on the page"] if got != text else []
    assert seen > 3000 and not wrong, wrong[:8]


def test_the_four_boxes_say_so_when_rounding_sets_them_a_tenth_apart():
    """Charged less lost is what was kept. Rounded one at a time, the three can miss that by a tenth, and a reader who checks the sum should be told why."""
    made = Environment(loader=FileSystemLoader(str(config.ROOT / "site" / "templates"))).from_string("{% from '_parts.html' import boxes %}{{ boxes('11.3%', '3.5 points', '7.8%', '2.1%', apart=apart) }}")
    assert "rounded on its own" in made.render(apart=True) and "rounded on its own" not in made.render(apart=False)
    lender = (config.ROOT / "site" / "templates" / "lender.html").read_text(encoding="utf-8")
    rule = Environment().from_string("{{ " + lender[lender.index("apart=") + 6:lender.index(") }}", lender.index("apart="))] + " }}")
    say = lambda charged, cost, kept: rule.render(priced="p", t=lambda key: {"p.charged": charged, "p.cost": cost, "p.return": kept}[key])
    assert say("11.3%", "3.5 points", "7.8%") == "False" and say("5.5%", "1.1 points", "4.4%") == "False" and say("5.4%", "1.1 points", "4.4%") == "True"
