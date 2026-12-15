"""Resample a gappy recording onto a regular grid at a common rate.

Recordings arrive at different rates (v35 104 Hz, NHANES 80 Hz, Capture-24/OxWalk 100 Hz) and
with gaps (separate sessions, dropped packets, file boundaries). Gaps are *preserved*, never
filled: each contiguous segment is put on a uniform grid at its native rate and then
polyphase-resampled (which includes the anti-aliasing filter) to the target rate.
"""

from __future__ import annotations

from fractions import Fraction
from itertools import pairwise

import numpy as np
import pandas as pd
from scipy.signal import resample_poly

from distrimuse_imu_mobility.schema import AXES, AccelRecording, epoch_ns

#: A jump in time larger than this many nominal sample periods starts a new segment.
GAP_FACTOR = 5.0


def contiguous_segments(index: pd.DatetimeIndex, fs: float) -> list[slice]:
    """Split ``index`` into slices with no gap larger than ``GAP_FACTOR / fs``."""
    if len(index) == 0:
        return []
    dt = np.diff(epoch_ns(index)) / 1e9
    breaks = np.flatnonzero(dt > GAP_FACTOR / fs) + 1
    bounds = np.concatenate([[0], breaks, [len(index)]])
    return [slice(int(a), int(b)) for a, b in pairwise(bounds) if b > a]


def _uniform(seg: pd.DataFrame, fs: float) -> tuple[pd.DatetimeIndex, np.ndarray]:
    t_ns = epoch_ns(seg.index)
    step_ns = 1e9 / fs
    n = int(np.floor((t_ns[-1] - t_ns[0]) / step_ns)) + 1
    grid_ns = t_ns[0] + np.round(np.arange(n) * step_ns).astype(np.int64)
    values = np.column_stack([np.interp(grid_ns, t_ns, seg[a].to_numpy(dtype=float)) for a in AXES])
    return pd.DatetimeIndex(grid_ns), values


def resample_recording(rec: AccelRecording, target_hz: float) -> AccelRecording:
    """Return ``rec`` on a uniform ``target_hz`` grid, segment by segment."""
    ratio = Fraction(target_hz / rec.fs).limit_denominator(1000)
    up, down = ratio.numerator, ratio.denominator
    min_len = 2 * max(up, down)
    frames: list[pd.DataFrame] = []
    for sl in contiguous_segments(rec.data.index, rec.fs):
        seg = rec.data.iloc[sl]
        if len(seg) < min_len:
            continue
        grid, values = _uniform(seg, rec.fs)
        if up == down:
            out, start = values, grid[0]
        else:
            out = resample_poly(values, up, down, axis=0, padtype="line")
            start = grid[0]
        idx = start + pd.to_timedelta(np.arange(len(out)) / target_hz, unit="s")
        frames.append(pd.DataFrame(out, index=pd.DatetimeIndex(idx), columns=list(AXES)))
    data = (
        pd.concat(frames)
        if frames
        else pd.DataFrame(columns=list(AXES), index=pd.DatetimeIndex([]), dtype=float)
    )
    return rec.with_data(data, fs=target_hz, resampled_from_hz=rec.fs)
