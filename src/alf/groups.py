"""How loans are put into groups, in one place, for SQL and for Python (docs/plan.md, section 5).

A group is stored as the position of its band, counted from zero. Minus one means the file does not say.
"""
from __future__ import annotations

import numpy as np

from . import config

NOT_STATED = -1
SCORE_RANGE = (250, 900)                          # anything outside this is not a consumer credit score


def _case(value: str, edges: tuple, known: str) -> str:
    """SQL for the position of a value among lower edges."""
    steps = " ".join(f"when {value} < {edge} then {i}" for i, edge in enumerate(edges[1:]))
    return f"(case when not ({known}) then {NOT_STATED} {steps} else {len(edges) - 1} end)"


SCORE_OK = f"(score between {SCORE_RANGE[0]} and {SCORE_RANGE[1]})"
LTV = "(amount * 1.0 / nullif(vehicle_value, 0))"

# Money in the loans table is in cents, and rates are in millionths.
SQL = {
    "rate_band": _case("rate", tuple(round(e * 1_000_000) for e in config.RATE_EDGES), "rate is not null"),
    "score_band": _case("score", config.SCORE_EDGES, f"coalesce({SCORE_OK}, false)"),
    "ltv_band": _case(LTV, config.LTV_EDGES, "coalesce(vehicle_value, 0) > 0 and coalesce(amount, 0) > 0"),
    "used": f"(case new_used when 1 then 0 when 2 then 1 else {NOT_STATED} end)",
    # Subsidy codes are bits: 1 is "no subsidy". Any other code, alone or with it, is a subsidy.
    "subsidized": f"(case when coalesce(subvented, 0) in (0, 128) then {NOT_STATED} when subvented = 1 then 0 else 1 end)",
}


def _names(edges: tuple, show) -> list[str]:
    out = [f"under {show(edges[1])}"]
    out += [f"{show(a)} to {show(b, True)}" for a, b in zip(edges[1:], edges[2:])]
    return out + [f"{show(edges[-1])} and up"]


def _pct(x: float, top: bool = False) -> str:
    return f"{x * 100:.0f}%"


RATE_NAMES = _names(config.RATE_EDGES, _pct)
SCORE_NAMES = _names(config.SCORE_EDGES, lambda x, top=False: f"{x - 1 if top else x}")
LTV_NAMES = ["under 80%", "80% to 99%", "100% to 119%", "120% to 139%", "140% and up"]
NAMES = {"rate_band": RATE_NAMES, "score_band": SCORE_NAMES, "ltv_band": LTV_NAMES, "used": ["new", "used"],
         "subsidized": ["not subsidized", "subsidized"]}
MISSING = {"rate_band": "no rate", "score_band": "no score", "ltv_band": "no vehicle value", "used": "not stated", "subsidized": "not stated"}


def score_band(score: np.ndarray) -> np.ndarray:
    """SQL["score_band"] for an array of scores."""
    known = (score >= SCORE_RANGE[0]) & (score <= SCORE_RANGE[1])
    return np.where(known, np.searchsorted(config.SCORE_EDGES, score, side="right") - 1, NOT_STATED)


def name(what: str, position: int) -> str:
    return MISSING[what] if position < 0 else NAMES[what][position]


def credit_group(score: float | None) -> str | None:
    """Subprime, near-prime or prime, from a pool's balance-weighted average score."""
    if score is None:
        return None
    return "subprime" if score < config.SUBPRIME_BELOW else "near-prime" if score < config.PRIME_FROM else "prime"
