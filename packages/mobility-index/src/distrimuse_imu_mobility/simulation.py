"""Simulated residents for demos and trend-detection checks: real valid days, resampled."""

from __future__ import annotations

import numpy as np
import pandas as pd

# Components that a declining resident moves, and in which direction (+1: falls with decline).
DECLINE_DIRECTION = {
    "mean_enmo_mg": 1,
    "steps": 1,
    "peak30_cadence": 1,
    "long_bout_share_60s": 1,
    "astp": -1,
    "relative_amplitude": 1,
    "interdaily_stability": 1,
    "sleep_efficiency": 1,
}


def simulated_resident(
    days: pd.DataFrame,
    n_days: int,
    rng: np.random.Generator,
    invalid_rate: float,
    decline: tuple[int, int, float] | None,
) -> pd.DataFrame:
    """Resample real valid days; optionally apply a linear decline (start, length, total frac)."""
    cols = [c for c in DECLINE_DIRECTION if c in days.columns]
    picks = days[cols].iloc[rng.integers(0, len(days), n_days)].reset_index(drop=True)
    sim = picks.astype(float)
    truth = np.zeros(n_days, dtype=bool)
    if decline is not None:
        start, length, frac = decline
        ramp = np.clip((np.arange(n_days) - start) / length, 0, 1)
        truth[start : start + length] = True
        for c in cols:
            factor = 1 - frac * ramp
            sim[c] = sim[c] * (factor if DECLINE_DIRECTION[c] > 0 else 1 / factor)
    sim["valid_day"] = rng.random(n_days) >= invalid_rate
    sim.index = pd.date_range("2026-01-01", periods=n_days, freq="D")
    sim["true_decline"] = truth
    return sim
