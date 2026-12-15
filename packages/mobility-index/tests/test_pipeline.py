"""End-to-end smoke test on a synthetic multi-day recording."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from distrimuse_imu_mobility.config import MetricsConfig, PreprocessingConfig
from distrimuse_imu_mobility.pipeline import compute_index, compute_recording
from distrimuse_imu_mobility.testing import T0, make_recording, synthetic_days


@pytest.fixture(scope="module")
def result(cfg: MetricsConfig):  # type: ignore[no-untyped-def]
    fast = cfg.model_copy(update={"preprocessing": PreprocessingConfig(resample_hz=20.0)})
    rng = np.random.default_rng(42)
    rec = make_recording(synthetic_days(3, 20.0, rng), fs=20.0)
    return compute_recording(rec, fast), fast


def test_daily_table_shape_and_wear(result) -> None:  # type: ignore[no-untyped-def]
    res, _ = result
    daily = res.daily
    assert list(daily.index) == list(pd.date_range(T0, periods=3, freq="D"))
    assert daily["valid_day"].all()
    assert {"mean_enmo_mg", "steps", "astp", "sleep_efficiency", "turn_events"} <= set(daily)


def test_steps_and_bouts_plausible(result) -> None:  # type: ignore[no-untyped-def]
    daily = result[0].daily
    # 13 walks × 600 s × 1.8 Hz ≈ 14 040 steps per day
    assert daily["steps"].between(12_000, 15_500).all()
    assert (daily["n_bouts"] >= 10).all()
    assert (daily["long_bout_share_300s"] > 0.9).all()


def test_sleep_window_found(result) -> None:  # type: ignore[no-untyped-def]
    res, _ = result
    night = res.nights.dropna(subset=["sleep_onset"]).iloc[0]
    assert night["sleep_onset"].hour in (22, 23, 0)
    assert night["wake_time"].hour in (6, 7, 8)


def test_index_runs_end_to_end(result) -> None:  # type: ignore[no-untyped-def]
    res, cfg = result
    out = compute_index(res.daily, cfg)
    assert len(out) == 3
    # Three days are below the 7-day cold start: nothing scored, but nothing crashes either.
    assert set(out["status"]) <= {"baseline_building", "invalid_wear"}


def test_injected_step_counter_and_calibration(cfg: MetricsConfig) -> None:
    """A supplied calibration skips preprocessing; the counter's name and model hash are kept."""
    from distrimuse_imu_mobility.preprocessing.calibration import CalibrationResult

    rec = make_recording(synthetic_days(1, 20.0, np.random.default_rng(7))[: 20 * 7200], 20.0)
    calib = CalibrationResult(False, "supplied", 0, 0.0, 0.0)
    seen = []

    class FixedCounter:
        name, window_s, model_sha256 = "fixed", 10.0, "abc123"

        def __call__(self, r):  # type: ignore[no-untyped-def]
            seen.append(r.fs)
            idx = pd.date_range(T0, periods=720, freq="10s", name="epoch")
            return pd.DataFrame({"walking": True, "steps": 1.5, "cadence_spm": 9.0}, index=idx)

    res = compute_recording(
        rec, cfg, assume_worn=True, step_counter=FixedCounter(), calibration=calib
    )
    assert seen == [20.0]  # not resampled to the configured 50 Hz
    assert res.calibration is calib
    day = res.daily.iloc[0]
    assert day["steps_backend"] == "fixed" and day["steps_model_sha256"] == "abc123"
    assert day["steps"] == pytest.approx(720 * 1.5)
    assert res.step_windows["steps"].sum() == pytest.approx(720 * 1.5)
