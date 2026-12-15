"""Schema checks, resampling, epoch features, calibration and non-wear."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from distrimuse_imu_mobility.config import CalibrationConfig, WearConfig
from distrimuse_imu_mobility.epochs import anglez_deg, enmo_g, epoch_features
from distrimuse_imu_mobility.preprocessing.calibration import calibrate, fit_calibration
from distrimuse_imu_mobility.preprocessing.nonwear import minute_wear
from distrimuse_imu_mobility.preprocessing.resample import resample_recording
from distrimuse_imu_mobility.schema import AccelRecording, SchemaError
from distrimuse_imu_mobility.testing import make_recording, still, walking


def test_schema_rejects_ms2() -> None:
    rng = np.random.default_rng(0)
    with pytest.raises(SchemaError, match="m/s"):
        make_recording(still(1000, rng) * 9.81, fs=50)


def test_schema_rejects_tz_aware() -> None:
    rng = np.random.default_rng(0)
    rec = make_recording(still(100, rng), fs=50)
    with pytest.raises(SchemaError, match="tz-naive"):
        AccelRecording(rec.data.tz_localize("UTC"), 50, "s1")


def test_resample_104_to_50_keeps_gravity_and_gaps() -> None:
    rng = np.random.default_rng(1)
    a = make_recording(still(104 * 60, rng), fs=104)
    b = make_recording(still(104 * 60, rng), fs=104, start=a.data.index[-1] + pd.Timedelta("1h"))
    rec = AccelRecording(pd.concat([a.data, b.data]), 104, "s1")
    out = resample_recording(rec, 50.0)
    assert out.fs == 50.0
    assert abs(len(out.data) - 2 * 50 * 60) <= 4
    mag = np.linalg.norm(out.data.to_numpy(), axis=1)
    assert np.median(mag) == pytest.approx(1.0, abs=0.01)
    gaps = np.diff(out.data.index.asi8) / 1e9
    assert gaps.max() > 3000  # the hour gap is preserved, not interpolated


def test_enmo_and_anglez_closed_form() -> None:
    v = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.1], [0.0, 0.0, 0.9], [1.0, 0.0, 0.0]])
    np.testing.assert_allclose(enmo_g(v), [0.0, 0.1, 0.0, 0.0], atol=1e-12)
    np.testing.assert_allclose(anglez_deg(v)[[0, 3]], [90.0, 0.0], atol=1e-9)


def test_epoch_features_minute_enmo() -> None:
    rng = np.random.default_rng(2)
    fs = 20
    v = still(fs * 120, rng, noise_g=0.0)
    v[:, 2] = 1.2  # 200 mg for two minutes
    feats = epoch_features(make_recording(v, fs), 60.0)
    assert len(feats) == 2
    np.testing.assert_allclose(feats["enmo_mg"], 200.0, atol=1e-6)
    np.testing.assert_allclose(feats["coverage"], 1.0)


def _random_orientations(n: int, rng: np.random.Generator) -> np.ndarray:
    d = rng.normal(size=(n, 3))
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def test_calibration_recovers_known_distortion() -> None:
    rng = np.random.default_rng(3)
    true_offset, true_scale = np.array([0.03, -0.02, 0.05]), np.array([1.02, 0.97, 1.01])
    points = (_random_orientations(300, rng) - true_offset) / true_scale
    res = fit_calibration(points, CalibrationConfig())
    assert res.applied
    np.testing.assert_allclose(res.offset, true_offset, atol=2e-3)
    np.testing.assert_allclose(res.scale, true_scale, atol=2e-3)
    assert res.error_after_g < res.error_before_g


def test_calibration_refuses_poor_sphere_coverage() -> None:
    rng = np.random.default_rng(4)
    points = still(300, rng, noise_g=0.01)  # all windows face the same way
    res = fit_calibration(points, CalibrationConfig())
    assert not res.applied
    assert res.reason == "insufficient_sphere_coverage"


def test_calibrate_disabled_is_identity() -> None:
    rng = np.random.default_rng(5)
    rec = make_recording(still(1000, rng), fs=50)
    out, res = calibrate(rec, CalibrationConfig(enabled=False))
    assert not res.applied
    pd.testing.assert_frame_equal(out.data, rec.data)


def test_nonwear_flags_motionless_hours() -> None:
    rng = np.random.default_rng(6)
    fs = 10
    hour = 3600 * fs
    v = np.concatenate(
        [
            still(2 * hour, rng, noise_g=0.001),  # tag on the table
            walking(3 * hour, fs, rng, amp_g=0.1),
        ]
    )  # worn and moving
    wear = minute_wear(make_recording(v, fs), WearConfig())
    assert not wear["wear"].iloc[30:90].any()  # well inside the still period
    assert wear["wear"].iloc[150:270].all()  # well inside the active period
