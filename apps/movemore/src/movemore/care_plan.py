"""Care-plan goals relative to a resident's own baseline: suggestions and progress (no LLM).

6,000 steps means nothing for many care-home residents. A physio or nurse sets targets from what
this resident usually does: the suggestion is a modest 10% above their usual, never above their
best four weeks so far.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from movemore.summaries import Workspace

#: A walk counts toward ``walks_per_day`` when it lasts at least this long.
WALK_MIN_S = 120
#: Goals a care plan may hold, with their allowed range.
PLAN_LIMITS: dict[str, tuple[float, float]] = {
    "steps_per_day": (200, 20000),
    "walks_per_day": (1, 30),
    "max_still_min": (30, 360),
}
USUAL_DAYS = 28
UPLIFT = 1.1


def _round100(v: float) -> int:
    return int(round(v / 100) * 100)


def walks_per_day(ws: Workspace, rid: str, min_s: float = WALK_MIN_S) -> pd.Series:
    """Walking bouts of at least ``min_s`` per day, on fully worn days only (0 when none)."""
    daily = ws.daily(rid)
    if not len(daily):
        return pd.Series(dtype=float)
    valid = daily.index[daily["valid_day"].astype(bool)]
    bouts = ws._concat_bouts(rid)
    if not len(bouts):
        return pd.Series(0.0, index=valid)
    long = bouts[bouts["duration_s"] >= min_s]
    per_day = long.groupby(pd.to_datetime(long["start"]).dt.normalize()).size()
    return per_day.reindex(valid, fill_value=0).astype(float)


def suggest(ws: Workspace, rid: str, as_of: pd.Timestamp) -> dict[str, Any]:
    """Their usual (median of the last 28 valid days), best 4 weeks, this week, and a target."""
    as_of = as_of.normalize()
    daily = ws.adjusted_daily(rid)
    if not len(daily):
        return {"valid_days": 0}
    valid = daily[daily["valid_day"].astype(bool)].loc[:as_of]
    steps = valid["steps"].dropna()
    recent = steps.loc[as_of - pd.Timedelta(days=USUAL_DAYS - 1) :]
    week = steps.loc[as_of - pd.Timedelta(days=6) :]
    rolling = steps.rolling(f"{USUAL_DAYS}D", min_periods=7).median()
    usual = float(recent.median()) if len(recent) else None
    best = float(rolling.max()) if rolling.notna().any() else None

    walks = walks_per_day(ws, rid).loc[:as_of]
    walks_recent = walks.loc[as_of - pd.Timedelta(days=USUAL_DAYS - 1) :]
    usual_walks = float(walks_recent.median()) if len(walks_recent) else None

    out: dict[str, Any] = {"valid_days": len(recent), "walk_min_s": WALK_MIN_S}
    out["steps"] = {
        "usual": _round100(usual) if usual is not None else None,
        "best_4_weeks": _round100(best) if best is not None else None,
        "this_week": _round100(float(week.mean())) if len(week) else None,
        "suggested": (
            min(_round100(usual * UPLIFT), _round100(best) if best else _round100(usual * UPLIFT))
            if usual
            else None
        ),
    }
    out["walks"] = {
        "usual": round(usual_walks, 1) if usual_walks is not None else None,
        "suggested": max(1, math.ceil(usual_walks * UPLIFT)) if usual_walks is not None else None,
    }
    return out


def clean_plan(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep known goals within range (None clears one) and the free-text fields."""
    plan: dict[str, Any] = {}
    for key, (lo, hi) in PLAN_LIMITS.items():
        v = raw.get(key)
        if v is None:
            continue
        if not isinstance(v, int | float) or not lo <= v <= hi:
            raise ValueError(f"{key} must be between {lo:g} and {hi:g}")
        plan[key] = int(v)
    for key, limit in (("set_by", 40), ("note", 300), ("review_on", 10)):
        if raw.get(key):
            plan[key] = str(raw[key]).strip()[:limit]
    return plan


def progress(ws: Workspace, rid: str, plan: dict[str, Any], as_of: pd.Timestamp) -> dict[str, Any]:
    """Days met out of the measurable days in the last 7, for each goal in the plan."""
    as_of = as_of.normalize()
    if not any(k in plan for k in PLAN_LIMITS):
        return {}
    start = as_of - pd.Timedelta(days=6)
    rows = ws.period(rid, str(start.date()), str(as_of.date()))["days"]
    walks = walks_per_day(ws, rid)
    out: dict[str, Any] = {}

    def tally(key: str, values: list[float | None], ok: Any) -> None:
        known = [v for v in values if v is not None and np.isfinite(v)]
        out[key] = {
            "target": plan[key],
            "met": sum(bool(ok(v)) for v in known),
            "of": len(known),
        }

    valid = [r for r in rows if r.get("has_data") and r.get("valid_day")]
    if "steps_per_day" in plan:
        tally(
            "steps_per_day", [r.get("steps") for r in valid], lambda v: v >= plan["steps_per_day"]
        )
    if "walks_per_day" in plan:
        counts = [float(walks.get(pd.Timestamp(r["date"]), 0.0)) for r in valid]
        tally("walks_per_day", list(counts), lambda v: v >= plan["walks_per_day"])
    if "max_still_min" in plan:
        tally(
            "max_still_min",
            [r.get("longest_sitting_min") for r in rows if r.get("has_data")],
            lambda v: v <= plan["max_still_min"],
        )
    return out
