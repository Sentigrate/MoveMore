"""Metric 0: valid wear time per day.

Input is the per-minute ``wear`` / ``coverage`` frame from
:func:`~distrimuse_imu_mobility.preprocessing.nonwear.minute_wear`. A day is valid when it has at
least ``min_wear_hours_per_day`` worn minutes. Every other daily metric carries this flag forward,
because without it "the resident moved less" and "the tag was on the nightstand" are the same value.
"""

from __future__ import annotations

import pandas as pd

from distrimuse_imu_mobility.config import WearConfig


def daily_wear(minutes: pd.DataFrame, cfg: WearConfig) -> pd.DataFrame:
    """Per calendar day: ``recorded_min``, ``wear_min``, ``wear_h`` and ``valid_day``."""
    if minutes.empty:
        return pd.DataFrame(columns=["recorded_min", "wear_min", "wear_h", "valid_day"])
    day = minutes.index.normalize()
    out = pd.DataFrame(
        {
            "recorded_min": (minutes["coverage"] > 0).groupby(day).sum(),
            "wear_min": minutes["wear"].astype(bool).groupby(day).sum(),
        }
    )
    out["wear_h"] = out["wear_min"] / 60.0
    out["valid_day"] = out["wear_h"] >= cfg.min_wear_hours_per_day
    out.index.name = "date"
    return out


def has_enough_valid_days(daily: pd.DataFrame, cfg: WearConfig) -> bool:
    """Whether a resident qualifies for an index at all (``min_valid_days`` valid days)."""
    return int(daily["valid_day"].sum()) >= cfg.min_valid_days
