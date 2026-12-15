"""Small helpers for the summaries: still stretches, onset deviation, JSON-safe series."""

from __future__ import annotations

import re
import uuid
from typing import Any

import numpy as np
import pandas as pd

from movemore.workouts import workout_mask


def still_stretches(
    minutes: pd.DataFrame,
    nights: pd.DataFrame,
    day: pd.Timestamp,
    light_mg: float,
    workouts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Awake, worn minutes below the light cut-point on ``day`` and the longest unbroken run.

    Sleep windows (onset → wake) and logged workouts are excluded: a night in bed or a bike ride
    (the wrist barely moves on a handlebar) doesn't count as sitting.
    """
    m = minutes.loc[day : day + pd.Timedelta(days=1) - pd.Timedelta(minutes=1)]
    if not len(m):
        return {"sitting_min": None, "longest_sitting_min": None}
    still = (m["wear"].fillna(False).astype(bool) & (m["enmo_mg"] < light_mg)).to_numpy(copy=True)
    still &= ~workout_mask(pd.DatetimeIndex(m.index), workouts or [])
    if len(nights) and "sleep_onset" in nights.columns:
        for r in nights.dropna(subset=["sleep_onset", "wake_time"]).itertuples():
            still &= ~((m.index >= r.sleep_onset) & (m.index < r.wake_time))
    longest = run = 0
    for s in still:
        run = run + 1 if s else 0
        longest = max(longest, run)
    return {"sitting_min": int(still.sum()), "longest_sitting_min": longest}


def onset_deviation(daily: pd.DataFrame, days: int = 7) -> pd.Series:
    """Minutes between each night's sleep onset and the median onset of the previous nights.

    Clock time is measured from noon, so 23:30 and 00:30 are an hour apart, not 23 hours.
    """
    if "sleep_onset" not in daily.columns:
        return pd.Series(dtype=float)
    onset = pd.to_datetime(daily["sleep_onset"])
    since_noon = ((onset - onset.dt.normalize()).dt.total_seconds() / 60 - 720) % 1440
    usual = since_noon.rolling(f"{days}D", closed="left", min_periods=3).median()
    return (since_noon - usual).abs().round()


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or f"resident-{uuid.uuid4().hex[:6]}"


def json_list(values: pd.Series, digits: int | None = None) -> list[Any]:
    """JSON-safe list: NaN/inf → None (minutes without samples are NaN)."""
    arr = values.to_numpy(dtype=float)
    if digits is not None:
        arr = np.round(arr, digits)
    return [None if not np.isfinite(v) else (int(v) if digits == 0 else float(v)) for v in arr]


def epoch_ms(index: pd.DatetimeIndex) -> list[float]:
    """Local wall-clock as epoch ms (the dashboard treats it as UTC for display)."""
    return (index.as_unit("ms").asi8.astype(float)).tolist()
