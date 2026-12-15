"""Metric 5: non-parametric rest–activity rhythm (Van Someren et al. 1999).

Over a multi-day window of worn minute-level ENMO:

* **IS** (interdaily stability, 0–1): how similar one day's hourly profile is to the next.
* **IV** (intradaily variability, ~0–2): how fragmented the hourly series is.
* **M10 / L5**: mean ENMO of the most active 10 h and least active 5 h of the average 24 h
  profile, with their clock onsets.
* **RA** (relative amplitude, 0–1): (M10 − L5) / (M10 + L5).

Hours with less than half their minutes worn are treated as missing. IV only uses pairs of
consecutive valid hours. The binding constraint is the window length (``min_days`` consecutive
valid days), so :func:`rolling_rest_activity` reports NaN until it is met.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import CircadianConfig

RHYTHM_COLUMNS = [
    "interdaily_stability",
    "intradaily_variability",
    "m10_mg",
    "l5_mg",
    "relative_amplitude",
    "m10_onset_h",
    "l5_onset_h",
    "rhythm_days",
]


def _binned(minutes: pd.DataFrame, bin_min: int) -> pd.Series:
    worn = minutes["enmo_mg"].where(minutes["wear"].astype(bool))
    grouped = worn.resample(f"{bin_min}min")
    mean, frac = grouped.mean(), grouped.count() / bin_min
    return mean.where(frac >= 0.5)


def _circular_extreme(profile: np.ndarray, width: int, largest: bool) -> tuple[float, int]:
    """Mean and onset index of the best circular window of ``width`` samples."""
    n = len(profile)
    ext = np.concatenate([profile, profile[: width - 1]])
    sums = np.convolve(np.nan_to_num(ext), np.ones(width), mode="valid")[:n]
    counts = np.convolve(~np.isnan(ext), np.ones(width), mode="valid")[:n]
    means = np.where(counts >= 0.5 * width, sums / np.maximum(counts, 1), np.nan)
    if np.all(np.isnan(means)):
        return float("nan"), -1
    idx = int(np.nanargmax(means) if largest else np.nanargmin(means))
    return float(means[idx]), idx


def rest_activity_rhythm(minutes: pd.DataFrame, cfg: CircadianConfig) -> dict[str, float]:
    """IS, IV, M10, L5, RA and onsets for the whole ``minutes`` frame (one analysis window)."""
    nan = dict.fromkeys(RHYTHM_COLUMNS, float("nan"))
    if minutes.empty:
        return nan
    x = _binned(minutes, cfg.bin_min)
    valid = x.dropna()
    if len(valid) < 2:
        return nan
    p = round(24 * 60 / cfg.bin_min)
    grand = valid.mean()
    total_var = float(((valid - grand) ** 2).sum())
    slot = (x.index.hour * 60 + x.index.minute) // cfg.bin_min
    hourly_profile = x.groupby(slot).mean()
    n = len(valid)
    is_ = (n * float(((hourly_profile - grand) ** 2).sum())) / (p * total_var) if total_var else 0.0

    diffs = x.diff().dropna()
    iv = (n * float((diffs**2).sum()) / len(diffs)) / total_var if total_var and len(diffs) else 0.0
    # The textbook form is N·Σ(Δx)² / ((N−1)·Σ(x−x̄)²); dividing by the number of valid pairs
    # instead of N−1 keeps IV unbiased when some hours are missing.

    worn = minutes["enmo_mg"].where(minutes["wear"].astype(bool))
    minute_of_day = worn.index.hour * 60 + worn.index.minute
    profile = worn.groupby(minute_of_day).mean().reindex(range(1440)).to_numpy()
    m10, m10_on = _circular_extreme(profile, cfg.m10_hours * 60, largest=True)
    l5, l5_on = _circular_extreme(profile, cfg.l5_hours * 60, largest=False)
    ra = (m10 - l5) / (m10 + l5) if (m10 + l5) > 0 else float("nan")
    return {
        "interdaily_stability": float(is_),
        "intradaily_variability": float(iv),
        "m10_mg": m10,
        "l5_mg": l5,
        "relative_amplitude": float(ra),
        "m10_onset_h": m10_on / 60.0 if m10_on >= 0 else float("nan"),
        "l5_onset_h": l5_on / 60.0 if l5_on >= 0 else float("nan"),
        "rhythm_days": float(minutes.index.normalize().nunique()),
    }


def rolling_rest_activity(
    minutes: pd.DataFrame, valid_day: pd.Series, cfg: CircadianConfig
) -> pd.DataFrame:
    """Rhythm metrics per day over the trailing ``min_days`` window ending on that day.

    A day gets values only if every day in its window is a valid wear day.
    """
    days = valid_day.index
    rows: dict[pd.Timestamp, dict[str, float]] = {}
    span = pd.Timedelta(days=cfg.min_days)
    for day in days:
        window_days = pd.date_range(day - pd.Timedelta(days=cfg.min_days - 1), day, freq="D")
        ok = valid_day.reindex(window_days).fillna(False).astype(bool).all()
        if not ok:
            rows[day] = dict.fromkeys(RHYTHM_COLUMNS, float("nan"))
            continue
        start = day + pd.Timedelta(days=1) - span
        window = minutes.loc[start : day + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)]
        rows[day] = rest_activity_rhythm(window, cfg)
    out = pd.DataFrame.from_dict(rows, orient="index", columns=RHYTHM_COLUMNS)
    out.index.name = "date"
    return out
