"""Metric 6: sleep window and sleep quality, native implementation.

Two published, diary-free algorithms on the 5 s z-angle series:

1. **Sleep period time window (SPT)** — HDCZA, van Hees et al. 2018 (Sci Rep 8:12975). Absolute
   z-angle change between consecutive epochs → 5 min rolling median → threshold at the 10th
   percentile × 15 (bounded to [0.13°, 0.50°]) → candidate blocks > 30 min, gaps < 60 min merged
   → the longest block in the noon-to-noon window is the SPT.
2. **Sleep vs wake inside the SPT** — sustained inactivity, van Hees et al. 2015: no z-angle
   change above 5° for at least 5 min counts as sleep.

From these: onset, wake time, SPT duration, total sleep time, efficiency (TST / SPT), WASO and
number of awakenings. This estimates the *sleep window*, not time in bed.
Non-worn epochs are never sleep candidates, so a tag on the nightstand does not read as sleep.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import SleepConfig
from distrimuse_imu_mobility.runs import drop_short_runs, fill_short_gaps, runs

NIGHT_COLUMNS = [
    "sleep_onset",
    "wake_time",
    "spt_h",
    "tst_h",
    "sleep_efficiency",
    "waso_min",
    "n_awakenings",
    "hdcza_threshold_deg",
]

SLEEP_TARGET_H = 7.0
"""Nightly total sleep time below which the shortfall component counts missing hours."""


def sleep_shortfall[T: (np.ndarray, pd.Series)](tst_h: T) -> T:
    """Hours of total sleep time below :data:`SLEEP_TARGET_H` per night; NaN stays NaN."""
    return np.maximum(SLEEP_TARGET_H - tst_h, 0.0)


@dataclass(frozen=True)
class SleepResult:
    nights: pd.DataFrame
    """One row per noon-to-noon window, indexed by the date the night *starts*."""
    epochs: pd.DataFrame
    """The input epochs with boolean ``in_spt`` and ``asleep`` columns added."""


def night_key(index: pd.DatetimeIndex, day_start_hour: int) -> pd.DatetimeIndex:
    return (index - pd.Timedelta(hours=day_start_hour)).normalize()


def _hdcza_window(
    angle: np.ndarray, worn: np.ndarray, epoch_s: float, cfg: SleepConfig
) -> tuple[np.ndarray, float]:
    """Boolean SPT mask for one noon-to-noon window and the threshold used."""
    n = len(angle)
    spt = np.zeros(n, dtype=bool)
    diff = np.abs(np.diff(angle, prepend=angle[:1]))
    med_win = max(1, round(cfg.angle_median_window_min * 60 / epoch_s))
    med = pd.Series(diff).rolling(med_win, center=True, min_periods=1).median().to_numpy()
    usable = worn & np.isfinite(med)
    if usable.sum() < med_win:
        return spt, float("nan")
    lo, hi = cfg.threshold_bounds_deg
    thr = float(
        np.clip(np.percentile(med[usable], cfg.percentile) * cfg.percentile_multiplier, lo, hi)
    )
    candidate = usable & (med < thr)
    per_min = 60 / epoch_s
    candidate = drop_short_runs(candidate, round(cfg.min_block_min * per_min) + 1)
    candidate = fill_short_gaps(candidate, round(cfg.max_gap_min * per_min) - 1)
    starts, lengths = runs(candidate).of(True)
    if len(starts):
        best = int(np.argmax(lengths))
        spt[starts[best] : starts[best] + lengths[best]] = True
    return spt, thr


def _sustained_inactivity(angle: np.ndarray, epoch_s: float, cfg: SleepConfig) -> np.ndarray:
    still = np.abs(np.diff(angle, prepend=angle[:1])) <= cfg.sustained_inactivity_deg
    return drop_short_runs(still, round(cfg.sustained_inactivity_min * 60 / epoch_s))


def detect_sleep(epochs: pd.DataFrame, epoch_s: float, cfg: SleepConfig) -> SleepResult:
    """Run HDCZA + sustained inactivity on a 5 s epoch frame (``anglez_deg``, ``wear``)."""
    out = epochs.copy()
    out["in_spt"] = False
    out["asleep"] = False
    rows: dict[pd.Timestamp, dict[str, object]] = {}
    keys = night_key(epochs.index, cfg.day_start_hour)
    for night, idx in pd.Series(np.arange(len(epochs)), index=keys).groupby(level=0):
        pos = idx.to_numpy()
        angle = epochs["anglez_deg"].to_numpy(dtype=float)[pos]
        worn = epochs["wear"].to_numpy(dtype=bool)[pos] & np.isfinite(angle)
        angle = np.where(np.isfinite(angle), angle, 0.0)
        if worn.sum() * epoch_s < cfg.min_window_hours * 3600:
            # Partial window (recording edge or heavy non-wear): HDCZA's percentile threshold
            # is not meaningful on a fraction of a day.
            rows[night] = _summarise_night(
                epochs.index[pos],
                np.zeros(len(pos), bool),
                np.zeros(len(pos), bool),
                epoch_s,
                float("nan"),
                cfg,
            )
            continue
        spt, thr = _hdcza_window(angle, worn, epoch_s, cfg)
        asleep = spt & _sustained_inactivity(angle, epoch_s, cfg) & worn
        out.iloc[pos, out.columns.get_loc("in_spt")] = spt
        out.iloc[pos, out.columns.get_loc("asleep")] = asleep
        rows[night] = _summarise_night(epochs.index[pos], spt, asleep, epoch_s, thr, cfg)
    nights = pd.DataFrame.from_dict(rows, orient="index", columns=NIGHT_COLUMNS)
    nights.index.name = "date"
    return SleepResult(nights=nights, epochs=out)


def _summarise_night(
    times: pd.DatetimeIndex,
    spt: np.ndarray,
    asleep: np.ndarray,
    epoch_s: float,
    thr: float,
    cfg: SleepConfig,
) -> dict[str, object]:
    if not spt.any():
        return {
            **dict.fromkeys(NIGHT_COLUMNS, np.nan),
            "sleep_onset": pd.NaT,
            "wake_time": pd.NaT,
            "hdcza_threshold_deg": thr,
        }
    first, last = np.flatnonzero(spt)[[0, -1]]
    spt_s = float(spt.sum() * epoch_s)
    tst_s = float(asleep.sum() * epoch_s)
    wake_inside = spt & ~asleep
    _, wake_lengths = runs(wake_inside[first : last + 1]).of(True)
    min_len = cfg.min_awakening_min * 60 / epoch_s
    return {
        "sleep_onset": times[first],
        "wake_time": times[last] + pd.Timedelta(seconds=epoch_s),
        "spt_h": spt_s / 3600,
        "tst_h": tst_s / 3600,
        "sleep_efficiency": tst_s / spt_s,
        "waso_min": (spt_s - tst_s) / 60,
        "n_awakenings": float((wake_lengths >= min_len).sum()),
        "hdcza_threshold_deg": thr,
    }


def regularity_pairs(
    start: pd.Timestamp,
    wear: np.ndarray,
    asleep: np.ndarray,
    days: set[pd.Timestamp],
    epoch_s: float = 5.0,
    day_start_hour: int = 12,
) -> dict[pd.Timestamp, tuple[int, int]]:
    """Main-sleep state matches and common wear 24 h apart, keyed by later morning.

    Compares the two sleep days (``day_start_hour`` to ``day_start_hour``) that end on the
    mornings of d − 1 and d, on epochs worn in both; a pair needs 18 h of common wear. Outside
    the detected main sleep window worn epochs count as awake. Only pass valid detected nights.
    """
    day_n = round(86400 / epoch_s)
    out: dict[pd.Timestamp, tuple[int, int]] = {}
    for d in days:
        if d - pd.Timedelta(days=1) not in days:
            continue
        earlier = d - pd.Timedelta(days=2) + pd.Timedelta(hours=day_start_hour)
        i = int((earlier - start).total_seconds() // epoch_s)
        lo, hi = max(0, i), min(i + day_n, len(wear) - day_n)
        if hi <= lo:
            continue
        a, b = slice(lo, hi), slice(lo + day_n, hi + day_n)
        use = wear[a] & wear[b]
        if use.sum() * epoch_s >= 18 * 3600:
            out[d] = (int(((asleep[a] == asleep[b]) & use).sum()), int(use.sum()))
    return out
