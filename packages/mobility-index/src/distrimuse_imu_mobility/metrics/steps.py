"""Metric 2: daily step count and peak cadence.

Takes the per-window step table from any :class:`~distrimuse_imu_mobility.backends.StepCounter`
and reports per day:

* ``steps`` — total steps in worn time.
* ``peak1_cadence`` — highest single-minute step count (steps/min).
* ``peak30_cadence`` — mean of the 30 highest minute step counts of the day, not necessarily
  consecutive (Tudor-Locke et al.). This measures *capacity* rather than opportunity, which makes it
  the more informative half of this metric.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import StepsConfig


def steps_per_minute(windows: pd.DataFrame) -> pd.Series:
    """Minute step totals of the (already wear-masked) step windows."""
    if windows.empty:
        return pd.Series(dtype=float)
    return windows["steps"].groupby(windows.index.floor("min")).sum().astype(float)


def daily_steps(per_minute: pd.Series, cfg: StepsConfig) -> pd.DataFrame:
    """Per day: ``steps``, ``peak1_cadence``, ``peak30_cadence``."""
    cols = ["steps", "peak1_cadence", "peak30_cadence"]
    if per_minute.empty:
        return pd.DataFrame(columns=cols)
    k = cfg.peak_cadence_top_minutes

    def _peak(x: pd.Series) -> float:
        top = np.sort(x.to_numpy())[::-1][:k]
        return float(np.pad(top, (0, k - len(top))).mean())

    grouped = per_minute.groupby(per_minute.index.normalize())
    out = pd.DataFrame(
        {
            "steps": grouped.sum(),
            "peak1_cadence": grouped.max(),
            "peak30_cadence": grouped.apply(_peak),
        }
    )
    out.index.name = "date"
    return out[cols]
