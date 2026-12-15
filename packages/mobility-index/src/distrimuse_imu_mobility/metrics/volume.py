"""Metric 1: daily activity volume — mean ENMO and minutes per intensity band.

Computed over **worn minutes only**. Mean ENMO is therefore "average acceleration while worn",
which is the right quantity for within-resident trends but is not GGIR's imputed 24 h average.
Bands use the wrist cut-points from Hildebrand et al. 2014 (rounded): sedentary < 45 mg,
light 45–100 mg, MVPA ≥ 100 mg. In a frail population these under-call intensity; use them for
trend within a resident, not as a diagnostic claim.
"""

from __future__ import annotations

import pandas as pd

from distrimuse_imu_mobility.config import VolumeConfig


def daily_volume(minutes: pd.DataFrame, cfg: VolumeConfig) -> pd.DataFrame:
    """Per day: ``mean_enmo_mg``, ``sedentary_min``, ``light_min``, ``mvpa_min``."""
    cols = ["mean_enmo_mg", "sedentary_min", "light_min", "mvpa_min"]
    worn = minutes[minutes["wear"].astype(bool) & minutes["enmo_mg"].notna()]
    if worn.empty:
        return pd.DataFrame(columns=cols)
    enmo = worn["enmo_mg"]
    day = worn.index.normalize()
    out = pd.DataFrame(
        {
            "mean_enmo_mg": enmo.groupby(day).mean(),
            "sedentary_min": (enmo < cfg.light_mg).groupby(day).sum(),
            "light_min": ((enmo >= cfg.light_mg) & (enmo < cfg.mvpa_mg)).groupby(day).sum(),
            "mvpa_min": (enmo >= cfg.mvpa_mg).groupby(day).sum(),
        }
    )
    out.index.name = "date"
    return out[cols]
