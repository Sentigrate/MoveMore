"""Metric 7: nocturnal restlessness and bed-exit candidates.

A restless episode is **≥ ``restless_turn_count`` turns within ``restless_window_s``** while in
bed, the same rule a TURN classifier's predictions are scored with. On free-living data a
*turn event* is a 1 s epoch inside the sleep window whose z-angle changes by more than
``movement_angle_deg`` or whose ENMO exceeds ``movement_enmo_mg``; events closer than
``min_event_gap_s`` are merged. A TURN classifier can be plugged in instead by passing its event
times to :func:`restless_episodes`.

Per night: number of turn events, restless episodes and minutes, mean ENMO during the fixed
``night_hours`` (00:00–06:00), and bed-exit candidates (walking bouts ≥ ``bed_exit_min_walk_s``
starting inside the sleep window). From the wrist we learn *when* and *how agitated*, not
*where* — that is radar's half.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import NocturnalConfig
from distrimuse_imu_mobility.schema import epoch_ns

NOCTURNAL_COLUMNS = [
    "turn_events",
    "restless_episodes",
    "restless_min",
    "night_enmo_mg",
    "bed_exits",
]


def turn_events(fine: pd.DataFrame, cfg: NocturnalConfig) -> pd.DatetimeIndex:
    """Times of posture-change events in a 1 s epoch frame (``anglez_deg``, ``enmo_mg``)."""
    if fine.empty:
        return pd.DatetimeIndex([])
    d_angle = fine["anglez_deg"].diff().abs()
    moving = (d_angle > cfg.movement_angle_deg) | (fine["enmo_mg"] > cfg.movement_enmo_mg)
    times = fine.index[moving.to_numpy()]
    if len(times) == 0:
        return times
    gaps = np.diff(epoch_ns(times)) / 1e9
    keep = np.concatenate([[True], gaps > cfg.min_event_gap_s])
    return times[keep]


def restless_episodes(events: pd.DatetimeIndex, cfg: NocturnalConfig) -> pd.DataFrame:
    """Merged spans where ≥ ``restless_turn_count`` events fall within ``restless_window_s``."""
    k, win = cfg.restless_turn_count, pd.Timedelta(seconds=cfg.restless_window_s)
    if len(events) < k:
        return pd.DataFrame(columns=["start", "end"])
    t = epoch_ns(events)
    # Event i closes a restless window if the event k-1 places earlier is within the window.
    closes = (t[k - 1 :] - t[: len(t) - k + 1]) <= win.value
    spans = [(events[i], events[i + k - 1]) for i in np.flatnonzero(closes)]
    merged: list[list[pd.Timestamp]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return pd.DataFrame(merged, columns=["start", "end"])


def nightly_nocturnal(
    fine: pd.DataFrame,
    nights: pd.DataFrame,
    minutes: pd.DataFrame,
    bouts: pd.DataFrame,
    cfg: NocturnalConfig,
) -> pd.DataFrame:
    """Per-night nocturnal metrics; ``nights`` is the sleep table (onset / wake time)."""
    rows: dict[pd.Timestamp, dict[str, float]] = {}
    h0, h1 = cfg.night_hours
    worn_enmo = minutes["enmo_mg"].where(minutes["wear"].astype(bool))
    for night, row in nights.iterrows():
        onset, wake = row["sleep_onset"], row["wake_time"]
        next_day = pd.Timestamp(night) + pd.Timedelta(days=1)
        night_slice = worn_enmo.loc[
            next_day + pd.Timedelta(hours=h0) : next_day
            + pd.Timedelta(hours=h1)
            - pd.Timedelta(seconds=1)
        ]
        night_enmo = float(night_slice.mean()) if night_slice.notna().any() else float("nan")
        if pd.isna(onset) or pd.isna(wake):
            rows[night] = {
                **dict.fromkeys(NOCTURNAL_COLUMNS, float("nan")),
                "night_enmo_mg": night_enmo,
            }
            continue
        events = turn_events(fine.loc[onset:wake], cfg)
        episodes = restless_episodes(events, cfg)
        restless_s = (
            float((episodes["end"] - episodes["start"]).dt.total_seconds().sum())
            if not episodes.empty
            else 0.0
        )
        exits = 0
        if not bouts.empty:
            in_spt = (bouts["start"] >= onset) & (bouts["start"] < wake)
            exits = int((in_spt & (bouts["duration_s"] >= cfg.bed_exit_min_walk_s)).sum())
        rows[night] = {
            "turn_events": float(len(events)),
            "restless_episodes": float(len(episodes)),
            "restless_min": restless_s / 60.0,
            "night_enmo_mg": night_enmo,
            "bed_exits": float(exits),
        }
    out = pd.DataFrame.from_dict(rows, orient="index", columns=NOCTURNAL_COLUMNS)
    out.index.name = "date"
    return out
