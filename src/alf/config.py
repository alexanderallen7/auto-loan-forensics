"""Paths, bands and the thresholds fixed in docs/plan.md."""
from __future__ import annotations

import os
import time
from pathlib import Path

ROOT = Path(os.environ.get("ALF_ROOT", Path(__file__).resolve().parents[2]))
DATA = Path(os.environ.get("ALF_DATA", ROOT / "data"))
LAKE = DATA / "lake"
WORK = DATA / "work"                             # parts of a deal still being loaded
RESULTS_JSON = ROOT / "results" / "results.json"
LIVE_JSON = ROOT / "results" / "live.json"      # numbers the weekly job recomputes
RESULTS_MD = ROOT / "RESULTS.md"
SITE_SRC = ROOT / "site"
SITE_OUT = ROOT / "_site"
FIGURES = ROOT / "docs" / "figures"


def save_text(path: Path, text: str, tries: int = 6, wait: float = 0.1) -> None:
    """Write a text file. On Windows another program can hold a file for a moment, so a refusal is tried again."""
    for i in range(tries):
        try:
            Path(path).write_text(text, encoding="utf-8", newline="\n")
            return
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(wait * 2 ** i)


# SEC access. The published limit is 10 requests a second, and this project stays at half of it in total.
SEC_REQUESTS_PER_SECOND = 5.0
FIRST_INDEX = (2016, 4)

# Bands (docs/plan.md, section 5). Lower edges, the last band is open.
RATE_EDGES = (0.0, 0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18, 0.20, 0.22, 0.24, 0.26, 0.28)
SCORE_EDGES = (0, 500, 540, 580, 620, 660, 700, 740, 780)
LTV_EDGES = (0.0, 0.80, 1.00, 1.20, 1.40)

# Groups of lenders, from the pool's balance-weighted average score at cutoff.
SUBPRIME_BELOW = 620
PRIME_FROM = 680
GOOD_SCORE = 660                                   # for comparing scores at the same rate: this and up, against under SUBPRIME_BELOW

# Checks against each deal's own reports (section 6): (share of the report's total, share of the pool).
TOL_COUNT = 0.001
TOL_CHARGEOFF = (0.01, 0.0005)
TOL_NET_LOSS = (0.05, 0.0010)
RATE_MEDIAN_RANGE = (0.001, 0.35)

# Question 1 (section 7).
JUDGE_MONTHS = 36
MIN_GROUP = 30                                   # no group smaller than this is ever shown
MIN_BAND_LOANS = 1000
PLACES = 7                                       # decimals kept in the site's data, so a figure a page rounds reads as it does in RESULTS.md
RETURN_DRAWS = 1000
COMPARED_YEARS = (2018, 2023)
TOO_GOOD_AUC = 0.80                              # above this inside a deal, a score is a bug until it has been traced

# Question 2 (section 8).
HORIZONS = (24, 36)
PERIOD_MONTHS = 3
FIRST_REFIT = "2020-01-01"
LAST_REFIT = "2024-07-01"
LOANS_PER_DEAL = 10_000
SEED = 20261224

# Question 3 (section 9).
RECENT_DEALS = 4
MIN_RATIO_MONTHS = 12
FORECAST_DRAWS = 2000
UPDATE_MONTHS = (6, 12)
SHRINK_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)


def _saved(name: str) -> str | None:
    """A Windows user variable set with setx, which programs already open at the time do not see."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except (ImportError, OSError):
        return None


def read_env(path: Path | None = None) -> dict[str, str]:
    """Settings from the shell, then .env (never committed), then Windows user variables."""
    path = Path(path or ROOT / ".env")
    found = {k: v for k in ("SEC_CONTACT", "ALF_THREADS") if (v := _saved(k))}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                found[key.strip()] = value.strip().strip('"').strip("'")
    found.update({k: v for k, v in os.environ.items() if k in ("SEC_CONTACT", "ALF_THREADS")})
    return found


def sec_contact() -> str:
    contact = read_env().get("SEC_CONTACT", "")
    if "@" not in contact:
        raise RuntimeError("SEC_CONTACT is not set. Put SEC_CONTACT=you@example.com in .env. "
                           "The SEC asks every automated client to name a contact.")
    return contact


def threads() -> int:
    return int(read_env().get("ALF_THREADS", 0)) or max(1, (os.cpu_count() or 4) - 4)
