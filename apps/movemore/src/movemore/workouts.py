"""Logged workouts: types, intensity weights and the minutes and steps they cover."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

WORKOUT_TYPES: dict[str, str] = {
    "cycling": "moderate",
    "walking": "moderate",
    "running": "vigorous",
    "swimming": "moderate",
    "strength": "moderate",
    "fitness": "moderate",
    "dancing": "moderate",
    "gardening": "moderate",
    "racket sport": "vigorous",
    "yoga": "light",
    "stairs": "moderate",
    "cooking": "light",
    "brushing teeth": "light",
    "commute": "light",
    "drinks": "light",
    "other": "moderate",
}

DEFAULT_DURATION_MIN: dict[str, int] = {
    "cycling": 45,
    "walking": 30,
    "running": 30,
    "swimming": 45,
    "strength": 60,
    "fitness": 45,
    "dancing": 45,
    "gardening": 60,
    "racket sport": 60,
    "yoga": 45,
    "stairs": 5,
    "cooking": 30,
    "brushing teeth": 2,
    "commute": 30,
    "drinks": 180,
    "other": 30,
}

CONTEXT_TYPES = {"drinks", "commute"}

NO_STEP_TYPES = {"cycling", "swimming", "strength", "yoga", "brushing teeth", "commute"}

INTENSITY_WEIGHT = {"light": 0.0, "moderate": 1.0, "vigorous": 2.0}

BRISK_RUN_MIN = 5


def window_mask(index: pd.DatetimeIndex, workouts: list[dict[str, Any]]) -> np.ndarray:
    """True for the minutes in ``index`` that fall inside any of the logged activities."""
    mask = np.zeros(len(index), dtype=bool)
    for w in workouts:
        start = pd.Timestamp(f"{w['date']} {w['start']}")
        end = start + pd.Timedelta(minutes=float(w["duration_min"]))
        mask |= (index >= start) & (index < end)
    return mask


def workout_mask(index: pd.DatetimeIndex, workouts: list[dict[str, Any]]) -> np.ndarray:
    """True for the minutes inside a logged workout; context events (drinks, a ride) don't count.

    Used to keep exercise out of the sitting stretches and the sensor's brisk minutes.
    """
    return window_mask(index, [w for w in workouts if w["type"] not in CONTEXT_TYPES])


def drop_workout_steps(day: dict[str, Any], workouts: list[dict[str, Any]]) -> int:
    """Zero the steps inside no-step workouts in a ``Workspace.day`` payload. Returns steps removed.

    Updates the per-minute steps, the hourly steps and ``metrics["steps"]`` in place.
    """
    nostep = [w for w in workouts if w["type"] in NO_STEP_TYPES]
    minutes = day.get("minutes")
    if not nostep or not minutes:
        return 0
    t = np.asarray(minutes["t"], dtype="int64")  # local wall clock as epoch ms
    inside = np.zeros(len(t), dtype=bool)
    for w in nostep:
        a = (pd.Timestamp(f"{w['date']} {w['start']}") - pd.Timestamp(0)) // pd.Timedelta(
            milliseconds=1
        )
        inside |= (t >= a) & (t < a + int(float(w["duration_min"]) * 60_000))
    steps = np.asarray([v or 0 for v in minutes["steps"]], dtype=float)
    removed = round(steps[inside].sum())
    steps[inside] = 0
    minutes["steps"] = [int(v) for v in steps]
    hourly = day.get("hourly_steps")
    if hourly:
        t0 = hourly["t"][0]
        per_hour = np.zeros(len(hourly["t"]))
        for ms, v in zip(t, steps, strict=True):
            k = int((ms - t0) // 3_600_000)
            if 0 <= k < len(per_hour):
                per_hour[k] += v
        hourly["steps"] = [int(v) for v in per_hour]
    metrics = day.get("metrics") or {}
    if metrics.get("steps") is not None:
        metrics["steps"] = max(0.0, float(metrics["steps"]) - removed)
    return removed


def brisk_minutes(
    minutes: pd.DataFrame, mvpa_mg: float, workouts: list[dict[str, Any]] | None = None
) -> pd.Series:
    """Per-day count of minutes in runs of >= ``BRISK_RUN_MIN`` worn minutes at >= ``mvpa_mg``.

    Minutes inside logged workouts are left out; the workout itself counts instead.
    """
    active = minutes["wear"].fillna(False).astype(bool) & (minutes["enmo_mg"] >= mvpa_mg)
    run_id = (active != active.shift()).cumsum()
    sustained = active & (active.groupby(run_id).transform("size") >= BRISK_RUN_MIN)
    sustained &= ~workout_mask(pd.DatetimeIndex(minutes.index), workouts or [])
    return sustained.groupby(minutes.index.normalize()).sum()
