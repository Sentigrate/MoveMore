"""Short scripted public datasets (fetched with ``imm-download``): walking sanity checks.

* **PAMAP2** — 9 subjects, dominant-wrist IMU at 100 Hz (±16 g accelerometer, m/s²), protocol
  activities incl. walking, Nordic walking, stairs, sitting, lying, ironing, vacuuming.
* **WISDM-2019 watch** — 51 subjects, smartwatch accelerometer at 20 Hz (m/s²), 3 min per activity
  incl. walking but also eating soup/chips/pasta/sandwich, drinking, typing, brushing teeth —
  the arm gestures the step gate must reject.

Neither has step counts; they validate the *walking gate* (metric 2/3) and cadence plausibility.
Recordings get a synthetic wall-clock start, so they are useless for anything time-of-day related.
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.constants import STANDARD_GRAVITY
from distrimuse_imu_mobility.io.base import LabelledRecording, dataset_path
from distrimuse_imu_mobility.schema import AccelRecording

G = STANDARD_GRAVITY
SYNTHETIC_START = pd.Timestamp("2026-01-05 09:00:00")

PAMAP2_ACTIVITIES = {
    1: "lying",
    2: "sitting",
    3: "standing",
    4: "walking",
    5: "running",
    6: "cycling",
    7: "nordic_walking",
    12: "ascending_stairs",
    13: "descending_stairs",
    16: "vacuum_cleaning",
    17: "ironing",
    24: "rope_jumping",
    0: "transient",
}
PAMAP2_WALKING = {"walking", "nordic_walking", "ascending_stairs", "descending_stairs"}

WISDM_ACTIVITIES = {
    "A": "walking",
    "B": "jogging",
    "C": "stairs",
    "D": "sitting",
    "E": "standing",
    "F": "typing",
    "G": "teeth",
    "H": "soup",
    "I": "chips",
    "J": "pasta",
    "K": "drinking",
    "L": "sandwich",
    "M": "kicking",
    "O": "catch",
    "P": "dribbling",
    "Q": "writing",
    "R": "clapping",
    "S": "folding",
}
WISDM_WALKING = {"walking", "stairs"}
# Gestures with no locomotion: any step counted here is a false positive.
WISDM_GESTURES = {
    "typing",
    "teeth",
    "soup",
    "chips",
    "pasta",
    "drinking",
    "sandwich",
    "writing",
    "clapping",
    "folding",
}


def load_pamap2() -> Iterator[LabelledRecording]:
    for path in sorted(dataset_path("pamap2").glob("subject*.dat")):
        raw = pd.read_csv(path, sep=r"\s+", header=None, usecols=[0, 1, 4, 5, 6])
        raw.columns = ["t", "activity_id", "x", "y", "z"]
        raw = raw.dropna(subset=["x", "y", "z"]).drop_duplicates("t").sort_values("t")
        index = SYNTHETIC_START + pd.to_timedelta(raw["t"] - raw["t"].iloc[0], unit="s")
        data = pd.DataFrame(
            raw[["x", "y", "z"]].to_numpy() / G, index=index, columns=["x", "y", "z"]
        )
        activity = raw["activity_id"].map(PAMAP2_ACTIVITIES).fillna("other").to_numpy()
        labels = pd.DataFrame(
            {"activity": activity, "walking": np.isin(activity, list(PAMAP2_WALKING))}, index=index
        )
        rec = AccelRecording(data, 100.0, f"pamap2-{path.stem[-3:]}", "pamap2")
        yield LabelledRecording(rec, labels)


def load_wisdm_watch() -> Iterator[LabelledRecording]:
    for path in sorted(dataset_path("wisdm_watch").glob("data_*_accel_watch.txt")):
        raw = pd.read_csv(
            path, header=None, names=["subject", "code", "t_ns", "x", "y", "z"], lineterminator="\n"
        )
        raw["z"] = pd.to_numeric(raw["z"].astype(str).str.rstrip(";"), errors="coerce")
        raw = raw.dropna().drop_duplicates("t_ns").sort_values("t_ns")
        # Activities were recorded back to back but with gaps between them; keep the true
        # spacing so the resampler sees the gaps instead of interpolating across activities.
        index = SYNTHETIC_START + pd.to_timedelta(raw["t_ns"] - raw["t_ns"].iloc[0], unit="ns")
        data = pd.DataFrame(
            raw[["x", "y", "z"]].to_numpy(dtype=float) / G, index=index, columns=["x", "y", "z"]
        )
        activity = raw["code"].map(WISDM_ACTIVITIES).fillna("other").to_numpy()
        labels = pd.DataFrame(
            {"activity": activity, "walking": np.isin(activity, list(WISDM_WALKING))}, index=index
        )
        rec = AccelRecording(data, 20.0, f"wisdm-{path.stem.split('_')[1]}", "wisdm_watch")
        yield LabelledRecording(rec, labels)
