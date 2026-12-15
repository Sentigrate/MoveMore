"""Non-wear detection (van Hees et al. 2011 / 2013, as in GGIR).

The recording is split into ``step_min`` blocks aligned to the clock. Each block is judged on a
``window_min`` window centred on it: the block is **non-wear** if, for at least ``min_axes`` of the
three axes, the standard deviation is below ``std_threshold_g`` *or* the value range is below
``range_threshold_g``. Minutes without data are never counted as worn.

Statistics are pooled from minute moments (:func:`epoch_moments`), so this is linear in the number
of minutes, not samples.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import WearConfig
from distrimuse_imu_mobility.epochs import epoch_moments, full_grid
from distrimuse_imu_mobility.schema import AXES, AccelRecording

#: A window with fewer samples than this fraction of nominal cannot be judged → non-wear.
MIN_WINDOW_COVERAGE = 0.5


def minute_wear(rec: AccelRecording, cfg: WearConfig) -> pd.DataFrame:
    """Per-minute ``coverage`` (fraction of expected samples) and boolean ``wear``."""
    moments = full_grid(epoch_moments(rec, 60.0), 60.0)
    if moments.empty:
        return pd.DataFrame(columns=["coverage", "wear"], index=pd.DatetimeIndex([], name="epoch"))
    moments["n"] = moments["n"].fillna(0.0)
    win = round(cfg.window_min)
    step = round(cfg.step_min)

    roll = moments.rolling(win, center=True, min_periods=1)
    n = roll["n"].sum()
    low_axes_std = np.zeros(len(moments), dtype=int)
    low_axes_rng = np.zeros(len(moments), dtype=int)
    for a in AXES:
        s = roll[f"{a}_sum"].sum()
        ss = roll[f"{a}_sumsq"].sum()
        var = (ss - s**2 / n.where(n > 0)) / (n - 1).where(n > 1)
        std = np.sqrt(var.clip(lower=0.0))
        rng = roll[f"{a}_max"].max() - roll[f"{a}_min"].min()
        low_axes_std += (std < cfg.std_threshold_g).to_numpy(dtype=int)
        low_axes_rng += (rng < cfg.range_threshold_g).to_numpy(dtype=int)

    expected = win * 60.0 * rec.fs
    window_ok = (n / expected).to_numpy() >= MIN_WINDOW_COVERAGE
    nonwear_centre = (low_axes_std >= cfg.min_axes) | (low_axes_rng >= cfg.min_axes) | ~window_ok

    # The decision taken at a block's centre minute applies to the whole block. Blocks are aligned
    # to the clock (the Unix epoch is midnight and 1440 is divisible by any sensible step). At the
    # recording edges the centre minute may be missing; those minutes keep their own decision.
    by_minute = pd.Series(nonwear_centre, index=moments.index)
    centre_time = moments.index.floor(pd.Timedelta(minutes=step)) + pd.Timedelta(minutes=step // 2)
    at_centre = by_minute.reindex(centre_time).to_numpy(dtype=float)
    block_nonwear = np.where(np.isnan(at_centre), nonwear_centre, at_centre).astype(bool)

    coverage = (moments["n"] / (60.0 * rec.fs)).clip(upper=1.0)
    wear = (~block_nonwear) & (coverage.to_numpy() >= MIN_WINDOW_COVERAGE)
    return pd.DataFrame({"coverage": coverage.to_numpy(), "wear": wear}, index=moments.index)
