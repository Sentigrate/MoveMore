"""Aggregate raw samples into fixed epochs.

Everything downstream of preprocessing works on epoch series, never on raw samples:

* :func:`epoch_features` — mean ENMO (mg), mean z-angle (deg) and sample coverage per epoch. The
  minute series feeds metrics 1, 4, 5; the 5 s series feeds sleep (6); the 1 s series feeds the
  nocturnal analysis (7).
* :func:`epoch_moments` — per-axis count / sum / sum of squares / min / max, which lets the
  non-wear detector compute 60 min window statistics from minute aggregates without re-reading
  the raw signal.

Epoch labels are the *start* time of the epoch, aligned to the wall clock (``floor``).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.schema import AXES, AccelRecording


def enmo_g(values: np.ndarray) -> np.ndarray:
    """Euclidean norm minus one, negatives truncated to zero (van Hees 2013). Input in g."""
    return np.maximum(np.linalg.norm(values, axis=1) - 1.0, 0.0)


def anglez_deg(values: np.ndarray) -> np.ndarray:
    """Wrist z-angle in degrees: atan(z / √(x² + y²)) (van Hees 2015/2018)."""
    x, y, z = values[:, 0], values[:, 1], values[:, 2]
    return np.degrees(np.arctan2(z, np.sqrt(x**2 + y**2)))


def _epoch_key(index: pd.DatetimeIndex, epoch_s: float) -> pd.DatetimeIndex:
    return index.floor(pd.Timedelta(seconds=epoch_s))


def epoch_features(rec: AccelRecording, epoch_s: float) -> pd.DataFrame:
    """Per-epoch mean ENMO (mg), mean axis values, z-angle of the mean vector, and coverage.

    The z-angle is computed from the epoch-mean acceleration vector rather than from a 5 s rolling
    median of the raw signal (GGIR). For 1–5 s epochs the two agree to within a degree for the
    posture changes HDCZA cares about, and this avoids a rolling median over ~10⁷ samples.
    """
    cols = ["enmo_mg", "x", "y", "z", "anglez_deg", "coverage"]
    if rec.data.empty:
        return pd.DataFrame(columns=cols, index=pd.DatetimeIndex([], name="epoch"), dtype=float)
    values = rec.data[list(AXES)].to_numpy(dtype=float)
    frame = pd.DataFrame(values, columns=list(AXES), index=rec.data.index)
    frame["enmo_mg"] = enmo_g(values) * 1000.0
    grouped = frame.groupby(_epoch_key(rec.data.index, epoch_s))
    out = grouped.mean()
    out["anglez_deg"] = anglez_deg(out[list(AXES)].to_numpy())
    out["coverage"] = (grouped.size() / (epoch_s * rec.fs)).clip(upper=1.0)
    out.index.name = "epoch"
    return out[cols]


def epoch_moments(rec: AccelRecording, epoch_s: float = 60.0) -> pd.DataFrame:
    """Per-epoch ``n`` and, per axis, ``sum``, ``sumsq``, ``min``, ``max`` (wide columns)."""
    data = rec.data[list(AXES)]
    key = _epoch_key(data.index, epoch_s)
    grouped = data.groupby(key)
    parts = {"n": grouped.size()}
    sums, sq, mins, maxs = grouped.sum(), (data**2).groupby(key).sum(), grouped.min(), grouped.max()
    for a in AXES:
        parts[f"{a}_sum"] = sums[a]
        parts[f"{a}_sumsq"] = sq[a]
        parts[f"{a}_min"] = mins[a]
        parts[f"{a}_max"] = maxs[a]
    out = pd.DataFrame(parts)
    out.index.name = "epoch"
    return out


def full_grid(epochs: pd.DataFrame, epoch_s: float) -> pd.DataFrame:
    """Reindex an epoch frame onto a gap-free grid from its first to last epoch (gaps → NaN)."""
    if epochs.empty:
        return epochs
    grid = pd.date_range(epochs.index[0], epochs.index[-1], freq=pd.Timedelta(seconds=epoch_s))
    return epochs.reindex(grid).rename_axis("epoch")
