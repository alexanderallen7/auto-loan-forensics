"""Which pages the site has, and the facts each template needs besides the registry."""
from __future__ import annotations

import csv
from pathlib import Path

from PIL import Image

from . import build, config, sitedata
from .groups import RATE_NAMES
from .results import slug
from .sitebuild import Page, SiteError, read_json, render_markdown, split_title


FILES = {"excel": config.ROOT / "excel" / "Auto_Loan_Deal_Model.xlsx", "report": config.ROOT / "powerbi" / "Auto_Loan_Report.pdf"}
PICTURES = {"excel": config.ROOT / "docs" / "figures" / "excel.png", "power_bi": config.ROOT / "docs" / "figures" / "power_bi.png", "databricks": config.ROOT / "docs" / "databricks" / "dashboard_returns.png"}


def pictures() -> dict[str, dict]:
    """The pictures of the workbook, the report and the dashboard that are there, with their sizes, so a page keeps their place while they load."""
    out = {}
    for name, path in PICTURES.items():
        if path.exists():
            with Image.open(path) as im:
                out[name] = {"src": f"pictures/{path.name}", "width": im.width, "height": im.height}
    return out


def unpublished(data: Path, deals: list[dict]) -> int:
    """How many of the deals publish no loss assumption. The page says the lender kept a slice of every class in them, so each one must say that."""
    without = [d["deal"] for d in deals if d["published_life"] is None]
    odd = [deal for deal in without if read_json(data / "deals" / f"{deal}.json")["keeps"] != "slice of every class"]
    if odd:
        raise SiteError(f"no loss assumption and no reason for it: {', '.join(odd)}")
    return len(without)


def lender_pages(data: Path) -> list[Page]:
    out = []
    for row in sorted(read_json(data / "lenders.json"), key=lambda r: r["name"]):
        one = read_json(data / "lenders" / f"{row['lender']}.json")
        deals = [dict(zip(one["columns"], r)) for r in one["rows"]]
        out.append(Page(f"lender-{row['lender']}.html", f"{row['name']} car loan deals", "lender.html",
                        {"lender": row, "deals": deals, "priced": f"pricing.lender.{slug(row['name'])}", "published": [d for d in deals if d["published_life"] is not None], "unpublished": unpublished(data, deals), "has_rates": one["rates"] is not None}))
    return out


def pages(data: Path) -> list[Page]:
    title, body = split_title(render_markdown(config.ROOT / "docs" / "primer.md"))
    lenders = read_json(data / "lenders.json")
    left_out = read_json(build.DATA / "left_out.json")
    return [Page("index.html", "Did the interest rate cover the losses?", context={"pictures": pictures()}),
            Page("rates.html", "Did the rate cover it?", context={"rate_bands": [{"name": name, "slug": slug(name)} for name in RATE_NAMES]}),
            Page("lenders.html", "Lenders", context={"lenders": lenders}),
            *lender_pages(data),
            Page("deals.html", "Deals"),
            Page("exeter-2022-1.html", "Case study: Exeter 2022-1", context={"deal": "exeter-2022-1"}),
            Page("santander-2022-1.html", "Case study: Santander Drive 2022-1", context={"deal": "santander-drive-2022-1"}),
            Page("model.html", "Which loans go bad?", context={"model": read_json(data / "model.json")}),
            Page("forecasts.html", "Four loss forecasts", context={"foresight": read_json(data / "foresight.json")}),
            Page("open.html", "Open deals", context={"open_now": read_json(data / "open.json"), "live": live(data)}),
            Page("primer.html", title, context={"primer": body}),
            Page("methods.html", "Methods", context={"left_out": left_out, "lenders": lenders}),
            Page("downloads.html", "Downloads", context={"files": downloads(data), **{k: f"files/{p.name}" if p.exists() else None for k, p in FILES.items()}})]


def live(data: Path) -> dict | None:
    """The running score of the stored forecasts, once the weekly job has some."""
    path = data / "live.json"
    return read_json(path) if path.exists() else None


def downloads(data: Path) -> list[dict]:
    """The CSV files a visitor can take away, with their columns read from the files."""
    out = []
    for path in sorted((data / "csv").glob("*.csv")):
        with open(path, encoding="utf-8", newline="") as f:
            columns = next(csv.reader(f))
        out.append({"name": path.name, "columns": columns, "each": sitedata.CSVS[path.name]})
    return out
