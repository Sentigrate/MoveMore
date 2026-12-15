"""Population profiles of NHANES study participants for the research dashboard.

Reads the person-level table of the NHANES extension run (everyone aged 60 or over in NHANES
2011-2014, index computed with the 8-bit edge student; see
research/protocols/nhanes_extension_2026-12-01.md). The table stays local. Mortality columns are
never sent to the browser.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from distrimuse_imu_mobility.config import IndexConfig

DEFAULT_STUDY = Path(".local/nhanes/person_level.csv")
AGE_BANDS = ((60, 70, "60–69"), (70, 80, "70–79"), (80, 200, "80+"))
FRAIL = 0.25  # common cut-off for a deficit-accumulation frailty index
#: (column, label, unit, decimals, higher_is_better); None when there is no better direction
HEALTH = [
    ("grip_kg", "Grip strength (both hands)", "kg", 1, True),
    ("dsst", "Processing speed (Digit Symbol test)", "points", 0, True),
    ("cerad_immediate", "Word list, immediate recall", "of 30", 0, True),
    ("cerad_delayed", "Word list, delayed recall", "of 10", 0, True),
    ("animal_fluency", "Animal naming in one minute", "animals", 0, True),
    ("phq9", "Depressive symptoms (PHQ-9)", "of 27", 0, False),
    ("self_rated_health", "Self-rated health (1 excellent – 5 poor)", "", 0, False),
    ("adl_count", "Daily-living activities with difficulty", "of 19", 0, False),
    ("condition_count", "Chronic conditions", "of 8", 0, False),
    ("frailty_index", "Frailty index", "", 2, False),
]
COMPONENT_LABEL = {
    "steps": ("Steps per day", "", 0),
    "mean_enmo_mg": ("Average activity (ENMO)", "mg", 1),
    "peak30_cadence": ("Walking pace (peak-30 cadence)", "steps/min", 0),
    "long_bout_share_60s": ("Share of steps in walks ≥1 min", "", 2),
    "astp": ("Fragmentation (ASTP)", "", 2),
    "relative_amplitude": ("Day/night contrast", "", 2),
    "interdaily_stability": ("Day-to-day regularity", "", 2),
    "sleep_efficiency": ("Sleep efficiency", "", 2),
}


def _num(v: Any, digits: int = 3) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v), digits)


def _band(age: float) -> str | None:
    return next((name for lo, hi, name in AGE_BANDS if lo <= age < hi), None)


def _share_below(values: pd.Series, v: float, higher_is_better: bool = True) -> float | None:
    """Share of the comparison group with a worse value (0–100), ties counted half."""
    x = values.dropna().to_numpy(float)
    if pd.isna(v) or not len(x):
        return None
    worse = (x < v) if higher_is_better else (x > v)
    return round(float(100 * (worse.sum() + 0.5 * (x == v).sum() - 0.5) / len(x)), 1)


class StudyProfiles:
    """Person-level NHANES study values, reloaded when the file changes."""

    def __init__(self, path: Path, cfg: IndexConfig) -> None:
        self.path = path.expanduser().resolve()
        self.cfg = cfg
        self._mtime: float | None = None
        self._table = pd.DataFrame()

    def table(self) -> pd.DataFrame:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            return pd.DataFrame()
        if mtime != self._mtime:
            t = pd.read_csv(self.path)
            t = t[t["included"].astype(bool)].set_index("SEQN")
            t["band"] = t["RIDAGEYR"].map(_band)
            self._table, self._mtime = t, mtime
        return self._table

    def summary(self, seqn: int) -> dict[str, Any] | None:
        """Fields for the NHANES list."""
        t = self.table()
        if seqn not in t.index:
            return None
        r = t.loc[seqn]
        return {
            "age": int(r["RIDAGEYR"]),
            "female": bool(r["RIAGENDR"] == 2),
            "mi_pop": _num(r["mi_pop"], 1),
            "walking_difficulty": None if pd.isna(r["limited"]) else bool(r["limited"] == 1),
            "frailty_index": _num(r["frailty_index"], 2),
        }

    def profile(self, seqn: int) -> dict[str, Any] | None:
        t = self.table()
        if seqn not in t.index:
            return None
        r = t.loc[seqn]
        # comparison group: same age band and sex
        band = t[(t["band"] == r["band"]) & (t["RIAGENDR"] == r["RIAGENDR"])]
        components = []
        for c, spec in self.cfg.components.items():
            label, unit, digits = COMPONENT_LABEL.get(c, (c, "", 2))
            better = spec.sign == 1
            components.append(
                {
                    "id": c,
                    "label": label,
                    "unit": unit,
                    "domain": spec.domain,
                    "value": _num(r[c], digits),
                    "band_median": _num(band[c].median(), digits),
                    "better_than_band": _share_below(band[c], r[c], better),
                }
            )
        health = []
        for c, label, unit, digits, better in HEALTH:
            health.append(
                {
                    "id": c,
                    "label": label,
                    "unit": unit,
                    "value": _num(r[c], digits),
                    "band_median": _num(band[c].median(), digits),
                    "better_than_band": _share_below(band[c], r[c], better),
                }
            )
        fi = r["frailty_index"]
        return {
            "seqn": seqn,
            "age": int(r["RIDAGEYR"]),
            "age_top_coded": bool(r["RIDAGEYR"] >= 80),
            "female": bool(r["RIAGENDR"] == 2),
            "bmi": _num(r["BMXBMI"], 1),
            "valid_days": int(r["n_valid_days"]),
            "band": r["band"],
            "n_band": len(band),
            "n_all": len(t),
            "mi_pop": _num(r["mi_pop"], 1),
            "mi_pop_band_median": _num(band["mi_pop"].median(), 1),
            "mi_pop_better_than_band": _share_below(band["mi_pop"], r["mi_pop"]),
            "mi_pop_better_than_all": _share_below(t["mi_pop"], r["mi_pop"]),
            "walking_difficulty": None if pd.isna(r["limited"]) else bool(r["limited"] == 1),
            "hospital_stay": None if pd.isna(r["hospital_stay"]) else bool(r["hospital_stay"]),
            "frail": None if pd.isna(fi) else bool(fi >= FRAIL),
            "components": components,
            "health": health,
            "mi_pop_histogram": _histogram(band["mi_pop"]),
        }


def _histogram(values: pd.Series, lo: float = 0, hi: float = 100, width: float = 2.5) -> dict:
    edges = np.arange(lo, hi + width, width)
    counts, _ = np.histogram(values.dropna().clip(lo, hi), bins=edges)
    return {"edges": [float(e) for e in edges], "counts": [int(c) for c in counts]}
