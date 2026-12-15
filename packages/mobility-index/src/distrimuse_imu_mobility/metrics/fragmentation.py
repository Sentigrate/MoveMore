"""Metric 4: activity fragmentation (Di et al. 2017; Schrack et al. 2019; ActFrag).

On the worn minute series, a minute is *active* when ENMO ≥ ``active_threshold_mg``. Runs of
active / sedentary minutes are cut at day boundaries and at non-wear minutes. Per day:

* ``astp`` — active-to-sedentary transition probability = 1 / mean active bout length (min⁻¹)
* ``satp`` — sedentary-to-active transition probability = 1 / mean sedentary bout length
* ``sed_bout_mean_min`` and ``sed_bout_gini`` — mean and Gini of sedentary bout lengths

ASTP rises when the same activity is delivered in shorter pieces, which is the early-decline
phenotype the index alerts on. It is only comparable across residents and over time
when the threshold and minimum bout length are held fixed.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import FragmentationConfig
from distrimuse_imu_mobility.runs import gini, runs

# State codes: 1 = active, 0 = sedentary, -1 = not worn / no data (breaks runs).
_ACTIVE, _SEDENTARY, _OFF = 1, 0, -1


def _day_fragmentation(state: np.ndarray, min_bout: int) -> dict[str, float]:
    r = runs(state)
    act = r.lengths[(r.kinds == _ACTIVE) & (r.lengths >= min_bout)]
    sed = r.lengths[(r.kinds == _SEDENTARY) & (r.lengths >= min_bout)]
    return {
        "astp": 1.0 / act.mean() if len(act) else float("nan"),
        "satp": 1.0 / sed.mean() if len(sed) else float("nan"),
        "active_bouts": float(len(act)),
        "sed_bout_mean_min": float(sed.mean()) if len(sed) else float("nan"),
        "sed_bout_gini": gini(sed) if len(sed) > 1 else float("nan"),
    }


def daily_fragmentation(minutes: pd.DataFrame, cfg: FragmentationConfig) -> pd.DataFrame:
    """Per-day fragmentation metrics from a minute frame with ``enmo_mg`` and ``wear``."""
    if minutes.empty:
        return pd.DataFrame(
            columns=["astp", "satp", "active_bouts", "sed_bout_mean_min", "sed_bout_gini"]
        )
    worn = minutes["wear"].astype(bool) & minutes["enmo_mg"].notna()
    state = np.where(
        ~worn, _OFF, np.where(minutes["enmo_mg"] >= cfg.active_threshold_mg, _ACTIVE, _SEDENTARY)
    )
    series = pd.Series(state, index=minutes.index)
    rows = {
        day: _day_fragmentation(s.to_numpy(), cfg.min_bout_min)
        for day, s in series.groupby(minutes.index.normalize())
    }
    out = pd.DataFrame.from_dict(rows, orient="index")
    out.index.name = "date"
    return out
