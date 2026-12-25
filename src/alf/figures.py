"""Pictures for the README and docs/figures, the replay as a GIF, and the image shown when the site is linked.

Everything is drawn from the site's own JSON and the results registry, so the pictures can't say anything
the site doesn't.
"""
from __future__ import annotations

import io
import json
import logging
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402
from PIL import Image  # noqa: E402

from . import config, rcheck  # noqa: E402
from .overview import month_in_words  # noqa: E402
from .results import Results  # noqa: E402
from .sitebuild import holds  # noqa: E402

logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)          # the fallback font has no semibold, and says so at every chart
OUT, DATA = config.ROOT / "docs" / "figures", config.SITE_SRC / "data"
INK, INK2, RULE, GRID, WASH, SLIP = "#16233f", "#4f5b74", "#a3aec1", "#e4e8ef", "#f2f5f9", "#fff1a8"
BLUE, RED, GOLD, GRAY = "#1f5fd1", "#d2391f", "#e39a00", "#a9b3c4"
WENT = (("charged_off", "Charged off", RED), ("late_60", "60 or more days late", "#ec9f3b"), ("late_30", "30 to 59 days late", "#f6d38f"), ("paying", "Paying", "#8fb0ea"),
        ("gone", "Paid off or bought back", "#d7dfec"))
STYLE = {"font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 11, "text.color": INK, "axes.edgecolor": RULE, "axes.labelcolor": INK2, "axes.labelsize": 10.5, "axes.spines.top": False,
         "axes.spines.right": False, "axes.spines.left": False, "axes.grid": True, "axes.grid.axis": "y", "axes.axisbelow": True, "grid.color": GRID, "xtick.color": INK2, "ytick.color": INK2,
         "xtick.major.size": 0, "ytick.major.size": 0, "legend.frameon": False, "figure.facecolor": "white", "savefig.facecolor": "white"}
SLAB = ["Rockwell", "DejaVu Serif"]
PERCENT = FuncFormatter(lambda v, _: f"{v * 100:.0f}%")
SOURCE = "Source: loan files and monthly reports filed with the SEC"


def _read(name: str) -> dict:
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def _page(title: str, below: str, source: str = SOURCE, panels: tuple[int, int] = (1, 1), high: float = 4.9, **grid):
    fig, axes = plt.subplots(*panels, figsize=(8, high), dpi=200, **grid)
    top = 1 - (0.95 if panels == (1, 1) else 1.12) / high                       # small charts have titles of their own
    fig.subplots_adjust(left=0.085, right=0.975, top=top, bottom=1.02 / high, wspace=0.12, hspace=0.42)
    fig.text(0.025, 1 - 0.2 / high, title, family=SLAB, fontsize=15, weight="bold", va="top")
    fig.text(0.025, 1 - 0.53 / high, below, color=INK2, fontsize=10.5, va="top")
    fig.text(0.025, 0.1 / high, textwrap.fill(source, 138), color=INK2, fontsize=8.5, va="bottom")
    return fig, axes


def returns_by_rate(res: Results):
    home = _read("home")
    cell, bands = home["cell"], home["bands"]
    x, kept = np.array(cell["charged"][:len(bands)]), np.array(cell["return"][:len(bands)])
    best, top = res.text("pricing.all.best_band"), res.text("pricing.all.top_band")
    alone = "pricing.top_lender."
    holds(res.value("pricing.all.top_band_return") < res.value("pricing.all.flat_low") and res.value(f"{alone}without.top_band_return_high") < res.value(f"{alone}without.same_band_return"), "the highest rates did not earn the most, with or without the biggest lender there")
    fig, ax = _page(f"Above about {res.text('pricing.all.best_band_floor')}, charging more stopped earning more",
                    f"Loans at {best} returned {res.text('pricing.all.best_band_return')} a year after losses. Loans at {top} returned {res.text('pricing.all.top_band_return')}, or {res.text(alone + 'without.top_band_return')} without {res.text(alone + 'name')}.",
                    f"{SOURCE}. {res.text('pricing.all.loans')} loans with no subsidized rate, in {res.text('pricing.all.deals')} deals. Each dot is a band of rates, most of them two points wide.")
    ax.fill_between(x, kept, x, color=RED, alpha=0.13, lw=0)
    ax.plot(x, x, color=RED, lw=1.8), ax.plot(x, kept, color=BLUE, lw=2.4, marker="o", ms=6.5, mec="white", mew=1.5)
    safe = cell["treasury"][-1]
    ax.axhline(safe, color=INK2, lw=1, ls=(0, (4, 3))), ax.text(x[0], safe - 0.004, f"2-year Treasury, {res.text('pricing.all.treasury')}", color=INK2, fontsize=9.5, va="top")
    ax.text(x[5] - 0.004, x[5] + 0.005, "What the loans charged", ha="right", weight="semibold"), ax.text(x[8], kept[8] - 0.033, "What was kept", ha="center", weight="semibold")
    ax.text(x[10], (x[10] + kept[10]) / 2, "Lost to unpaid loans", ha="center", va="center", color="#8f2413", weight="semibold")
    ax.set(xlabel="Interest rate charged", ylabel="Percent a year", ylim=(0, 0.3), xlim=(x[0] - 0.006, x[-1] + 0.006)), ax.xaxis.set_major_formatter(PERCENT), ax.yaxis.set_major_formatter(PERCENT)
    return fig


def returns_by_year(res: Results):
    rates = _read("rates")
    years = [y for y in rates["by_year"]["main"] if int(res.value("rule.compared_first")) <= int(y) <= int(res.value("rule.compared_last"))]
    peaks = {y: rates["by_year"]["main"][y]["peak"] for y in years}
    holds(peaks[years[0]] == peaks[years[-1]] and max(peaks.values()) - min(peaks.values()) >= 4, "the best rate was the same in the first and last year and moved a lot in between")
    fig, axes = _page(f"The best rate was the same in {years[0]} and {years[-1]}, and moved a lot in between", "Yearly return after losses by interest rate, for deals sold in each year. The dashed line is the 2-year Treasury.",
                      f"{SOURCE}. Loans with no subsidized rate. A band needs {res.text('rule.band_loans')} loans to be drawn. The ringed dot is the year's best band.", (2, 3), 5.8, sharex=True, sharey=True)
    middle = np.array([max(e + 0.01, 0.03) for e in rates["rate_edges"]])
    for ax, year in zip(axes.flat, years):
        y = rates["by_year"]["main"][year]
        kept = np.array([np.nan if v is None else v for v in y["returns"]], float)
        ax.axhline(0, color=RULE, lw=0.8), ax.axhline(y["treasury"], color=INK2, lw=1, ls=(0, (4, 3))), ax.plot(middle, kept, color=BLUE, lw=2, marker="o", ms=3.6, mec="white", mew=0.7)
        if y["peak"] is not None and y["peak"] >= 0:
            ax.plot(middle[y["peak"]], kept[y["peak"]], "o", ms=9, mfc="none", mec=INK, mew=1.4)
        ax.set_title(f"Sold in {year}", loc="left", fontsize=10.5, weight="semibold", color=INK), ax.xaxis.set_major_formatter(PERCENT), ax.yaxis.set_major_formatter(PERCENT), ax.spines["bottom"].set_visible(False)
    fig.supxlabel("Interest rate charged", color=INK2, fontsize=10.5, y=0.1)
    return fig


def expected_by_year(res: Results):
    of = lambda y, k: res.value(f"model.24.year.{y}.{k}")
    years = [str(y) for y in range(2020, 2030) if f"model.24.year.{y}.actual" in res.entries]
    gone, told = [of(y, "actual") for y in years], [of(y, "boosted.expected") for y in years]
    auc = [of(y, "boosted.auc") for y in years]
    holds(min(auc) > 0.75 and max(auc) - min(auc) < 0.05 and max(abs(t / g - 1) for t, g in zip(told, gone)) > 0.25, "the ranking held every year and the level did not")
    fig, ax = _page("The model ranked loans well every year, but the level was often off", "Loans charged off within 24 months: what gradient boosting expected on the day of the sale, and what happened.",
                    f"{SOURCE}. {res.text('model.24.deals')} deals the model had never seen. AUC is how often it gives the loan that went bad the higher risk, inside a deal.")
    at = np.arange(len(years))
    ax.vlines(at, np.minimum(gone, told), np.maximum(gone, told), color=RULE, lw=2, zorder=1)
    ax.scatter(at, told, s=80, color=BLUE, ec="white", lw=1.5, zorder=3, label="Expected"), ax.scatter(at, gone, s=80, color=RED, ec="white", lw=1.5, zorder=3, label="Happened")
    for i, y in enumerate(years):
        for v, k, c in ((told[i], "boosted.expected", BLUE), (gone[i], "actual", RED)):
            ax.annotate(res.text(f"model.24.year.{y}.{k}"), (i, v), (10, 0), textcoords="offset points", va="center", fontsize=9.5)
    ax.set_xticks(at, [f"Sold in {y}\nAUC {res.text(f'model.24.year.{y}.boosted.auc')}" for y in years]), ax.set(ylim=(0, max(gone + told) * 1.18), xlim=(-0.4, len(years) - 0.4), ylabel="Share of loans")
    ax.yaxis.set_major_formatter(PERCENT), ax.legend(loc="upper left", ncols=2, handletextpad=0.2, columnspacing=1.2)
    return fig


def forecast_misses(res: Results):
    names = (("a", "Lender's published number", GOLD), ("b", "Published number, corrected", GRAY), ("c", "Lender's recent deals", GRAY), ("d", "Loan model", BLUE))
    miss = lambda k, t: res.value(f"foresight.{t}.{k}.error")
    holds(not res.value("foresight.model_adds") and all(miss("d", t) < miss(k, t) for t in ("24", "36") for k in "abc"), "the loan model had the smallest miss and did not pass")
    fig, axes = _page("The loan model missed by the least, but failed the plan's test", "Average miss in a deal's net loss, in points of its pool, with 95% intervals. Forecasts are as of the day of the sale.",
                      f"{SOURCE}. The plan asked for a clear win over both of the middle two at both ages.", (1, 2), 4.1, sharex=True, sharey=True)
    fig.subplots_adjust(left=0.27)
    for ax, target in zip(axes, ("24", "36")):
        v = lambda k: 100 * res.value(f"foresight.{target}.{k}")
        for i, (k, name, color) in enumerate(names):
            y = len(names) - 1 - i
            ax.hlines(y, v(f"{k}.error_low"), v(f"{k}.error_high"), color=color, lw=2.6), ax.plot(v(f"{k}.error"), y, "o", ms=9, color=color, mec="white", mew=1.4)
            ax.annotate(f"{v(f'{k}.error'):.2f}", (v(f"{k}.error"), y), (0, 8), textcoords="offset points", ha="center", fontsize=9.5)
        ax.set_yticks(range(len(names)), [n for _, n, _ in names][::-1], color=INK), ax.grid(axis="y", visible=False), ax.grid(axis="x"), ax.set(ylim=(-0.5, 3.6), xlabel="Points of the pool")
        ax.set_xlim(0, 105 * max(res.value(f"foresight.{t}.{k}.error_high") for t in ("24", "36") for k in "abcd")), ax.set_title(f"After {target} months, {res.text(f'foresight.{target}.deals')} deals", loc="left", fontsize=10.5, weight="semibold")
    return fig


def published_losses(res: Results):
    key = "foresight.actual_over_published.24"
    years = [str(y) for y in range(2017, 2030) if f"{key}.years.{y}.median" in res.entries and res.value(f"{key}.years.{y}.deals") >= 5]
    middle, above, count = ([res.value(f"{key}.years.{y}.{k}") for y in years] for k in ("median", "above", "deals"))
    holds(max(middle) < 1, "the middle deal of every year lost less than published")
    fig, ax = _page("After two years, most deals had lost less than their lenders published", "Net loss over the lender's published assumption after 24 months. The bar is the middle deal of each year of sale.",
                    f"{SOURCE}. {res.text(f'{key}.deals')} deals whose lender published a number. A published assumption is an accounting input and not a promise.", high=5.1)
    fig.subplots_adjust(bottom=1.2 / 5.1)
    at = np.arange(len(years))
    ax.bar(at, middle, 0.62, color=RED), ax.axhline(1, color=GOLD, lw=2), ax.text(-0.42, 1.015, "Same as published", fontsize=9.5, va="bottom")
    for i, m in enumerate(middle):
        ax.text(i, m + 0.015, f"{m * 100:.0f}%", ha="center", va="bottom", weight="semibold")
    ax.set_xticks(at, [f"{y}\n{a} of {n}" for y, a, n in zip(years, above, count)]), ax.set(ylim=(0, 1.15), xlim=(-0.5, len(years) - 0.5), xlabel="Year of sale, and how many of its deals lost more than published")
    ax.yaxis.set_major_formatter(PERCENT)
    return fig


def r_against_python(res: Results):
    t = pd.read_csv(rcheck.KEPT / "curves.csv").dropna(subset=["python_charged_off"])
    groups = [g for g in ("under 500", "540 to 579", "620 to 659", "700 to 739") if g in set(t.group)]
    fig, ax = _page("Written twice, in Python and in R, the survival curves are the same", "Santander Drive loans charged off by each month after the cutoff, by credit score. Lines are Python, dots are R.",
                    f"{SOURCE}. {res.text('validation.curves.loans')} loans in {res.text('validation.curves.deals')} deals. The largest gap anywhere is {res.text('validation.curves.worst_gap')}.")
    fig.subplots_adjust(right=0.86)
    for g, color in zip(groups, ("#8f2413", RED, "#6690dd", BLUE)):
        c = t[t.group == g].sort_values("age")
        c = c[c.age <= 60]
        ax.plot(c.age, c.python_charged_off, color=color, lw=1.8), ax.plot(c.age[2::3], c.r_charged_off[2::3], "o", ms=5, mfc="white", mec=color, mew=1.5)
        ax.text(61, c.python_charged_off.iloc[-1], g[0].upper() + g[1:], va="center", fontsize=10)
    ax.set(xlabel="Months since the cutoff", ylabel="Share of loans", xlim=(0, 60.5), ylim=(0, None)), ax.yaxis.set_major_formatter(PERCENT)
    return fig


CHARTS = {"returns_by_rate": returns_by_rate, "returns_by_year": returns_by_year, "expected_by_year": expected_by_year, "forecast_misses": forecast_misses, "published_losses": published_losses,
          "r_against_python": r_against_python}


def draw(name: str, res: Results, out: Path = OUT) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(STYLE):
        fig = CHARTS[name](res)
        fig.savefig(out / f"{name}.png", dpi=200, metadata={"Software": None})
        plt.close(fig)
    return out / f"{name}.png"


def squares(shares: list[float]) -> list[int]:
    """Shares as whole squares that add up to 100: round down, and the rest go to the largest remainders."""
    raw = np.array(shares) * 100
    out = np.floor(raw + 1e-9).astype(int)
    for i in np.argsort(-(raw - out), kind="stable")[:100 - out.sum()]:
        out[i] += 1
    return out.tolist()


def forecast_lines(deal: dict) -> list[tuple[list[float], str, str]]:
    """The forecasts from the day of the sale that a replay shows: the simplest one there is, and the loan model's."""
    curves = deal["curves"]
    simple = [("a", "The lender's published number", GOLD)] if curves.get("a") else [("c", "The lender's recent deals", INK2)]
    return [(curves[k], name, color) for k, name, color in (*simple, ("d", "The loan model", BLUE)) if curves.get(k)]


def replay(deal: dict, path: Path = OUT / "replay.gif", every: int = 2) -> Path:
    """A deal month by month: its loans as 100 squares, and its losses beside the forecasts from the day of the sale."""
    m, last = deal["months"], min(len(deal["months"]["age"]), len(deal["hundred"]["paying"]) - 1)
    steps = sorted({*range(0, last + 1, every), last})
    ages, net = [0, *m["age"]], [0, *m["net"]]
    lines, end = forecast_lines(deal), max(ages)
    high = max(*net, *(v for line, *_ in lines for v in line[:end + 1])) * 1.12
    top = max((line[min(end, len(line) - 1)] for line, *_ in lines), default=0)
    frames = []
    with plt.rc_context(STYLE):
        for i in steps:
            fig = plt.figure(figsize=(8, 4.3), dpi=110)
            fig.text(0.03, 0.95, deal["name"], family=SLAB, fontsize=16, weight="bold", va="top")
            when = "The day the pool was fixed" if i == 0 else f"Month {ages[i]}, {month_in_words(m['month'][i - 1])}"
            fig.text(0.03, 0.865, f"{when}: {net[i] * 100:.2f}% of the pool lost so far", fontsize=11.5, color=INK2, va="top")
            left, got = fig.add_axes((0.03, 0.2, 0.31, 0.577)), squares([deal["hundred"][k][i] or 0 for k, *_ in WENT])
            colors = [c for n, (_, _, c) in zip(got, WENT) for _ in range(n)]
            for j, c in enumerate(colors):
                left.add_patch(Rectangle((j % 10, 9 - j // 10), 0.88, 0.88, fc=c, lw=0))
            left.set(xlim=(0, 10), ylim=(0, 10)), left.axis("off")
            for j, (n, (_, name, c)) in enumerate(zip(got, WENT)):
                x, y = 0.03 + 0.17 * (j % 2) + (0.0 if j < 4 else 0), 0.14 - 0.048 * (j // 2)
                fig.patches.append(Rectangle((x, y - 0.004), 0.011, 0.021, fc=c, transform=fig.transFigure, lw=0)), fig.text(x + 0.016, y + 0.006, f"{name}: {n}", fontsize=7.8, va="center")
            ax = fig.add_axes((0.44, 0.2, 0.53, 0.577))
            for line, name, color in lines:                          # the higher line has its name above it, the lower one below
                late, above = line[2 * end // 3:end + 1] or [0], line[min(end, len(line) - 1)] == top
                ax.plot(range(len(line)), line, color=color, lw=1.8, ls=(0, (5, 3))), ax.text(end, max(late) + high * 0.015 if above else min(late) - high * 0.03, name, ha="right", va="bottom" if above else "top", fontsize=9.5)
            ax.plot(ages[:i + 1], net[:i + 1], color=RED, lw=3), ax.plot(ages[i], net[i], "o", color=RED, ms=8, mec="white", mew=1.5)
            ax.set(xlim=(0, end + 0.5), ylim=(0, high), xlabel="Months since the cutoff", ylabel="Net loss, share of the pool"), ax.yaxis.set_major_formatter(PERCENT)
            shot = io.BytesIO()
            fig.savefig(shot, format="png"), plt.close(fig)
            frames.append(Image.open(shot).convert("RGB").quantize(64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
    path.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=[900] + [140] * (len(frames) - 2) + [3500], loop=0, optimize=True)
    return path


def preview(res: Results, path: Path = config.SITE_SRC / "assets" / "preview.png") -> Path:
    """The four boxes of a loan contract, turned to the lender's side. 1200 by 630 is the size link previews use."""
    boxes = (("Rate charged", "pricing.all.charged", "a year"), ("Lost to unpaid loans", "pricing.all.cost", "a year"), ("Kept after losses", "pricing.all.return", "a year"), ("The safe choice", "pricing.all.treasury", "2-year Treasury"))
    with plt.rc_context(STYLE):
        fig = plt.figure(figsize=(12, 6.3), dpi=100)
        fig.text(0.05, 0.88, "What happened to the loans", family=SLAB, fontsize=46, weight="bold", va="center")
        fig.text(0.05, 0.755, f"{res.text('data.loans_words')} U.S. car loans in {res.text('data.deals')} deals, followed month by month", fontsize=22, color=INK2, va="center")
        ax = fig.add_axes((0.05, 0.27, 0.9, 0.38))
        ax.set(xlim=(0, 4), ylim=(0, 1)), ax.axis("off")
        for i, (name, key, unit) in enumerate(boxes):
            ax.add_patch(Rectangle((i, 0), 1, 1, fc=SLIP if i == 2 else "white", ec=INK, lw=2.4, clip_on=False))
            ax.text(i + 0.07, 0.84, name, fontsize=17, weight="semibold", va="center"), ax.text(i + 0.07, 0.45, res.text(key).replace(" points", ""), family=SLAB, fontsize=44, weight="bold", va="center", color=RED if i == 1 else INK)
            ax.text(i + 0.07, 0.12, "points a year" if "points" in res.text(key) else unit, fontsize=15, color=INK2, va="center")
        fig.text(0.05, 0.13, f"Loans at {res.text('pricing.all.best_band')} returned {res.text('pricing.all.best_band_return')}. Loans at {res.text('pricing.all.top_band')} returned {res.text('pricing.all.top_band_return')}.", fontsize=22, va="center")
        fig.savefig(path, dpi=100, metadata={"Software": None})
        plt.close(fig)
    return path


def build(res: Results, log=print) -> None:
    for name in CHARTS:
        draw(name, res)
    replay(_read("deals/exeter-2022-1"))
    preview(res)
    log(f"figures: {len(CHARTS)} charts, a replay and the preview image")
