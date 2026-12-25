"""The numbers the two case-study pages quote, taken from the same tables as every other page."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import foresight, sitedata
from .groups import RATE_NAMES
from .ingest import deal_months as D
from .overview import came_back, month_in_words
from .results import Results, fmt_big, fmt_int, fmt_num, fmt_pct

CASES = {"exeter": "exeter-2022-1", "santander": "santander-drive-2022-1"}


def run(res: Results, deals: pd.DataFrame, book: dict[str, foresight.Deal], facts: list[dict]) -> None:
    """`facts` are the lines of `overview.each_deal`."""
    res.drop_prefix("case.")
    known = {f["deal"]: f for f in facts}
    for name, deal in CASES.items():
        if deal in book:
            one(res, name, deals[deals.deal == deal].reset_index(drop=True), book, book[deal], known[deal])


def one(res: Results, name: str, row: pd.DataFrame, book: dict[str, foresight.Deal], deal: foresight.Deal, facts: dict) -> None:
    add = lambda key, value, text, note: res.add(f"case.{name}.{key}", value, text, "cases.one", f"{deal.deal}: {note}")
    percent = lambda key, value, note, digits=2: add(key, float(value), fmt_pct(value, digits), note)
    add("last_month", int(row.last_period[0]), month_in_words(int(row.last_period[0])), "month of the last report")
    for age in (3, 12, 24, 36):
        if (lost := deal.at(age)) is not None:
            percent(f"month{age}", lost, f"net loss by month {age}, share of the balance at cutoff")
        if deal.curve is not None:
            percent(f"published{age}", deal.curve[age], f"the lender's published loss by month {age}")
    stand = sitedata.hundred(deal.deal).iloc[-1]
    add("charged_off", float(stand.charged_off), fmt_int(stand.charged_off * 100), "loans charged off, of every 100")
    add("gone", float(stand.gone), fmt_int(stand.gone * 100), "loans paid off or bought back, of every 100")
    t = pq.read_table(D.DEAL_MONTHS / f"{deal.deal}.parquet", columns=["charged_off", "recovered"]).to_pandas()
    percent("recovery_rate", came_back(t.charged_off.sum(), t.recovered.sum(), facts["sold_first"]), "share of the charged-off balances that came back", 0)
    helped = facts["helped"]
    if helped["late_loans"]:
        add("late_loans", helped["late_loans"], fmt_int(helped["late_loans"]), "loans the lender bought back while they were 60 or more days late")
        add("late_paid", helped["late"], fmt_big(helped["late"]), "what it paid for them"), percent("late_share", helped["late"] / facts["pool"], "the same as a share of the balance at cutoff", 1)
    if helped["fees"]:
        add("fees", helped["fees"], fmt_big(helped["fees"]), "servicing fees the lender gave up")
    if deal.curve is not None:
        factor, used = foresight.correction(book, deal)
        add("factor", factor, fmt_num(factor, 2), f"actual over published losses on the lender's {len(used)} earlier deals")
        percent("corrected", float(row.published_life[0]) * factor, "the published assumption for the life of the loans times that factor")
    bands = sitedata.deal_bands(row)
    if bands:
        percent("return", bands["return"][-1], "yearly return after losses, loans with no subsidized rate", 1)
        drawn = [i for i in range(len(RATE_NAMES)) if bands["return"][i] is not None]
        high, best = drawn[-1], max(drawn, key=lambda i: bands["return"][i])
        for key, i, what in (("top", high, "highest rate band drawn"), ("best", best, "rate band with the highest return")):
            percent(f"{key}_return", bands["return"][i], f"yearly return after losses in the {what}", 1)
            add(f"{key}_band", RATE_NAMES[i], RATE_NAMES[i], what)
        above = [bands["return"][i] > bands["treasury"][i] for i in drawn]
        add("bands_over_treasury", int(np.sum(above)), fmt_int(np.sum(above)), "rate bands that returned more than the 2-year Treasury"), add("bands_drawn", len(drawn), fmt_int(len(drawn)), "rate bands drawn")
        percent("treasury", bands["treasury"][-1], "2-year Treasury yield on the cutoff date", 1)
