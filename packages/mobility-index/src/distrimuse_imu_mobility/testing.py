"""Synthetic recordings with analytically known metric values, shared by the test suites."""

from __future__ import annotations

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.schema import AXES, AccelRecording

T0 = pd.Timestamp("2026-01-05 00:00:00")  # a Monday, local wall clock

__all__ = [
    "T0",
    "make_recording",
    "minute_frame",
    "postures",
    "still",
    "synthetic_days",
    "walking",
]


def make_recording(
    values: np.ndarray, fs: float, start: pd.Timestamp = T0, subject: str = "s1"
) -> AccelRecording:
    idx = start + pd.to_timedelta(np.arange(len(values)) / fs, unit="s")
    return AccelRecording(pd.DataFrame(values, index=idx, columns=list(AXES)), fs, subject)


def still(
    n: int,
    rng: np.random.Generator,
    noise_g: float = 0.002,
    direction: tuple[float, float, float] | np.ndarray = (0.0, 0.0, 1.0),
) -> np.ndarray:
    """A motionless wrist: gravity along ``direction`` plus sensor noise."""
    d = np.asarray(direction, dtype=float)
    d = d / np.linalg.norm(d)
    return d + rng.normal(0.0, noise_g, size=(n, 3))


def walking(
    n: int, fs: float, rng: np.random.Generator, step_hz: float = 1.8, amp_g: float = 0.25
) -> np.ndarray:
    """Gravity on z plus a vertical impact oscillation at the step frequency."""
    t = np.arange(n) / fs
    out = still(n, rng, noise_g=0.01)
    out[:, 2] += amp_g * np.sin(2 * np.pi * step_hz * t)
    out[:, 0] += 0.5 * amp_g * np.sin(np.pi * step_hz * t)  # arm swing at stride frequency
    return out


def minute_frame(
    enmo_mg: np.ndarray, start: pd.Timestamp = T0, wear: np.ndarray | None = None
) -> pd.DataFrame:
    """A minute-level frame (the input of metrics 1, 4, 5) from an ENMO vector."""
    idx = pd.date_range(start, periods=len(enmo_mg), freq="min")
    w = np.ones(len(enmo_mg), dtype=bool) if wear is None else wear
    return pd.DataFrame({"enmo_mg": enmo_mg.astype(float), "wear": w, "coverage": 1.0}, index=idx)


def postures(
    n_samples: int,
    fs: float,
    every_s: float,
    spread: float,
    rng: np.random.Generator,
    noise_g: float,
) -> np.ndarray:
    """Hold a random wrist orientation, changing it every ``every_s`` seconds."""
    seg = int(every_s * fs)
    parts = []
    for start in range(0, n_samples, seg):
        d = np.array([0.1, 0.3, 0.9]) + rng.normal(0, spread, 3)
        parts.append(still(min(seg, n_samples - start), rng, noise_g=noise_g, direction=d))
    return np.concatenate(parts)


def synthetic_days(days: int, fs: float, rng: np.random.Generator) -> np.ndarray:
    """Sleep 23–07 (posture shift every 20 min), active arm postures by day, a 10 min walk
    at the top of every hour from 08 to 20."""
    chunks = []
    hour = int(3600 * fs)
    for _ in range(days):
        for h in range(24):
            if h >= 23 or h < 7:
                c = postures(hour, fs, every_s=1200, spread=0.4, rng=rng, noise_g=0.004)
            else:
                c = postures(hour, fs, every_s=2, spread=0.5, rng=rng, noise_g=0.02)
                if 8 <= h <= 20:
                    c[: int(600 * fs)] = walking(int(600 * fs), fs, rng)
            chunks.append(c)
    return np.concatenate(chunks)
