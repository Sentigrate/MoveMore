"""Trend and alert rules on the daily index.

* :func:`detect_trends`: a trend is a change of at least ``min_relative_change`` (5 %) over a
  ``window_days`` (one month) window. The slope is the Theil–Sen estimator (robust to single bad
  days) and significance is Kendall's τ against time.
* :func:`persistent_alerts` flags runs of ``persistence_days`` consecutive scored days with the
  composite z at or below ``z_threshold``. Both thresholds are provisional until set with the care
  teams.
* :func:`trend_overlap` scores detected against true trend spans: a true span counts as found
  when a detected span covers ≥ 50 % of it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import kendalltau, theilslopes

from distrimuse_imu_mobility.config import AlertConfig, TrendConfig
from distrimuse_imu_mobility.runs import runs


def detect_trends(index: pd.Series, cfg: TrendConfig) -> pd.DataFrame:
    """Per day: Theil–Sen slope over the trailing window, relative change, p-value, flag."""
    s = index.astype(float)
    rows = {}
    for end in s.index:
        win = s.loc[end - pd.Timedelta(days=cfg.window_days - 1) : end].dropna()
        if len(win) < max(7, cfg.window_days // 2):
            rows[end] = (np.nan, np.nan, np.nan, 0)
            continue
        t = (win.index - win.index[0]).days.to_numpy(dtype=float)
        slope, intercept, *_ = theilslopes(win.to_numpy(), t)
        start_level = intercept
        rel = slope * (cfg.window_days - 1) / start_level if start_level else np.nan
        p = kendalltau(t, win.to_numpy()).pvalue
        flag = (
            int(np.sign(rel))
            if (abs(rel) >= cfg.min_relative_change and p <= cfg.max_p_value)
            else 0
        )
        rows[end] = (slope, rel, p, flag)
    out = pd.DataFrame.from_dict(
        rows,
        orient="index",
        columns=["trend_slope_per_day", "trend_rel_change", "trend_p", "trend_flag"],
    )
    # Overlapping windows are re-tested every day, which inflates false alarms; a trend only
    # counts once the window flag has held for ``min_persistence_days`` consecutive calendar
    # days. A day missing from ``index`` breaks the run.
    calendar = pd.date_range(out.index.min(), out.index.max(), freq="D")
    raw = out["trend_flag"].reindex(calendar, fill_value=0).to_numpy()
    persistent = np.zeros(len(raw), dtype=int)
    for direction in (-1, 1):
        starts, lengths = runs(raw == direction).of(True)
        for st, n in zip(starts, lengths, strict=True):
            if n >= cfg.min_persistence_days:
                persistent[st + cfg.min_persistence_days - 1 : st + n] = direction
    out["trend_flag_raw"] = out["trend_flag"]
    out["trend_flag"] = pd.Series(persistent, index=calendar).reindex(out.index)
    out.index.name = "date"
    return out


def persistent_alerts(index_table: pd.DataFrame, cfg: AlertConfig, z_clip: float) -> pd.Series:
    """Boolean per day: composite z ≤ threshold for ``persistence_days`` consecutive days."""
    z = (index_table["mobility_index"] - 50.0) / (50.0 / z_clip)
    full = z.reindex(pd.date_range(z.index.min(), z.index.max(), freq="D"))
    low = (full <= cfg.z_threshold).to_numpy()
    alert = np.zeros(len(low), dtype=bool)
    starts, lengths = runs(low).of(True)
    for s, length in zip(starts, lengths, strict=True):
        if length >= cfg.persistence_days:
            alert[s + cfg.persistence_days - 1 : s + length] = True
    return pd.Series(alert, index=full.index, name="alert").reindex(z.index)


def trend_spans(
    flags: pd.Series, direction: int, window_days: int
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Convert per-day flags (flag at window end) into [start, end] trend spans."""
    hit = (flags == direction).to_numpy()
    starts, lengths = runs(hit).of(True)
    idx = flags.index
    return [
        (idx[s] - pd.Timedelta(days=window_days - 1), idx[s + n - 1])
        for s, n in zip(starts, lengths, strict=True)
    ]


def trend_overlap(
    detected: list[tuple[pd.Timestamp, pd.Timestamp]],
    truth: list[tuple[pd.Timestamp, pd.Timestamp]],
    min_overlap: float = 0.5,
) -> dict[str, float]:
    """Precision/recall of trend spans; a match needs ≥ ``min_overlap`` of the true span covered."""

    def _ov(a: tuple[pd.Timestamp, pd.Timestamp], b: tuple[pd.Timestamp, pd.Timestamp]) -> float:
        inter = (min(a[1], b[1]) - max(a[0], b[0])).days + 1
        return max(inter, 0) / ((b[1] - b[0]).days + 1)

    matched_truth = sum(any(_ov(d, t) >= min_overlap for d in detected) for t in truth)
    matched_det = sum(any(_ov(d, t) >= min_overlap for t in truth) for d in detected)
    return {
        "trend_recall": matched_truth / len(truth) if truth else float("nan"),
        "trend_precision": matched_det / len(detected) if detected else float("nan"),
        "n_detected": float(len(detected)),
        "n_true": float(len(truth)),
    }
