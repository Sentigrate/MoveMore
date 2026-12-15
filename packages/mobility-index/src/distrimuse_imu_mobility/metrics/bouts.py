"""Metric 3: walking-bout structure.

Walking windows from the step counter are merged into bouts (gaps ≤ ``max_gap_s`` bridged, bouts
shorter than ``min_bout_s`` dropped). Per day:

* ``n_bouts``, ``median_bout_s``, ``longest_bout_s``
* ``long_bout_share_60s`` / ``long_bout_share_300s`` — share of the day's bout steps taken in bouts
  of at least 60 s / 5 min. Long-bout share degrades before the daily total moves.
* ``bout_cadence_median`` and ``bout_cadence_cv`` — cadence within bouts ≥ 60 s and its
  coefficient of variation across their windows.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import BoutsConfig
from distrimuse_imu_mobility.epochs import full_grid
from distrimuse_imu_mobility.runs import drop_short_runs, fill_short_gaps, runs

BOUT_COLUMNS = ["start", "end", "duration_s", "steps", "cadence_spm"]


def walking_bouts(windows: pd.DataFrame, window_s: float, cfg: BoutsConfig) -> pd.DataFrame:
    """One row per walking bout: start, end, duration, steps and mean cadence."""
    if windows.empty or not windows["walking"].any():
        return pd.DataFrame(columns=BOUT_COLUMNS)
    grid = full_grid(windows, window_s)
    walking = grid["walking"].fillna(False).to_numpy(dtype=bool)
    walking = fill_short_gaps(walking, int(cfg.max_gap_s // window_s))
    walking = drop_short_runs(walking, int(np.ceil(cfg.min_bout_s / window_s)))
    steps = grid["steps"].fillna(0).to_numpy(dtype=float)
    starts, lengths = runs(walking).of(True)
    rows = []
    for s, length in zip(starts, lengths, strict=True):
        duration = length * window_s
        n_steps = float(steps[s : s + length].sum())
        rows.append(
            {
                "start": grid.index[s],
                "end": grid.index[s] + pd.Timedelta(seconds=duration),
                "duration_s": duration,
                "steps": n_steps,
                "cadence_spm": n_steps * 60.0 / duration,
            }
        )
    return pd.DataFrame(rows, columns=BOUT_COLUMNS)


def daily_bouts(bouts: pd.DataFrame, windows: pd.DataFrame, cfg: BoutsConfig) -> pd.DataFrame:
    """Per-day bout statistics (see module docstring)."""
    thresholds = cfg.long_bout_thresholds_s
    share_cols = [f"long_bout_share_{int(t)}s" for t in thresholds]
    cols = [
        "n_bouts",
        "median_bout_s",
        "longest_bout_s",
        *share_cols,
        "bout_cadence_median",
        "bout_cadence_cv",
    ]
    if bouts.empty:
        return pd.DataFrame(columns=cols)
    rows = {}
    for day, b in bouts.groupby(bouts["start"].dt.normalize()):
        total = b["steps"].sum()
        row: dict[str, float] = {
            "n_bouts": float(len(b)),
            "median_bout_s": float(b["duration_s"].median()),
            "longest_bout_s": float(b["duration_s"].max()),
        }
        for t, col in zip(thresholds, share_cols, strict=True):
            row[col] = float(b.loc[b["duration_s"] >= t, "steps"].sum() / total) if total else 0.0
        long_b = b[b["duration_s"] >= 60.0]
        cad = _within_bout_cadence(long_b, windows)
        row["bout_cadence_median"] = float(np.median(cad)) if len(cad) else float("nan")
        row["bout_cadence_cv"] = (
            float(np.std(cad) / np.mean(cad)) if len(cad) > 1 and np.mean(cad) > 0 else float("nan")
        )
        rows[day] = row
    out = pd.DataFrame.from_dict(rows, orient="index", columns=cols)
    out.index.name = "date"
    return out


def _within_bout_cadence(bouts: pd.DataFrame, windows: pd.DataFrame) -> np.ndarray:
    parts = [
        windows.loc[(windows.index >= b.start) & (windows.index < b.end), "cadence_spm"]
        .loc[lambda s: s > 0]
        .to_numpy()
        for b in bouts.itertuples()
    ]
    return np.concatenate(parts) if parts else np.array([])
