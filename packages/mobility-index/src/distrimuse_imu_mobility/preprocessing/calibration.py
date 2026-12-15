"""Gravity-based auto-calibration (van Hees et al. 2014, J Appl Physiol 117:738–44).

During stationary periods the only acceleration is gravity, so a perfectly calibrated sensor
reads ‖a‖ = 1 g. Stationary 10 s window means scatter around a slightly shifted, slightly
stretched sphere; we fit a per-axis offset and scale that pulls them back onto the unit sphere:

    a_cal[k] = offset[k] + scale[k] · a_raw[k]

Without this step every ENMO cut-point silently shifts from tag to tag.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import CalibrationConfig
from distrimuse_imu_mobility.schema import AXES, AccelRecording


@dataclass(frozen=True)
class CalibrationResult:
    applied: bool
    reason: str
    n_stationary_windows: int
    error_before_g: float
    error_after_g: float
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def stationary_means(data: pd.DataFrame, cfg: CalibrationConfig) -> np.ndarray:
    """Per-axis means of non-overlapping windows whose per-axis std is below threshold."""
    if data.empty:
        return np.empty((0, 3))
    key = data.index.floor(pd.Timedelta(seconds=cfg.window_s))
    grouped = data[list(AXES)].groupby(key)
    means, stds, counts = grouped.mean(), grouped.std(), grouped.size()
    expected = counts.max()
    ok = (stds < cfg.stationary_std_g).all(axis=1) & (counts >= 0.9 * expected)
    return means.loc[ok].to_numpy(dtype=float)


def _sphere_error(points: np.ndarray) -> float:
    return float(np.mean(np.abs(np.linalg.norm(points, axis=1) - 1.0)))


def fit_calibration(points: np.ndarray, cfg: CalibrationConfig) -> CalibrationResult:
    """Fit offset/scale to stationary window means ``points`` (N×3, in g)."""
    n = len(points)
    err0 = _sphere_error(points) if n else float("nan")
    if n < cfg.min_stationary_windows:
        return CalibrationResult(False, "too_few_stationary_windows", n, err0, err0)
    if not (
        (points.min(axis=0) < -cfg.min_axis_coverage_g).all()
        and (points.max(axis=0) > cfg.min_axis_coverage_g).all()
    ):
        return CalibrationResult(False, "insufficient_sphere_coverage", n, err0, err0)

    offset, scale = np.zeros(3), np.ones(3)
    prev = np.inf
    for _ in range(cfg.max_iter):
        curr = offset + scale * points
        closest = curr / np.linalg.norm(curr, axis=1, keepdims=True)
        for k in range(3):
            # Least squares: closest[:, k] ≈ offset[k] + scale[k] · raw[:, k]
            design = np.column_stack([np.ones(n), points[:, k]])
            (offset[k], scale[k]), *_ = np.linalg.lstsq(design, closest[:, k], rcond=None)
        err = _sphere_error(offset + scale * points)
        if abs(prev - err) < cfg.tol:
            break
        prev = err

    err1 = _sphere_error(offset + scale * points)
    if err1 >= err0 or err1 > cfg.max_final_error_g:
        return CalibrationResult(False, "fit_did_not_improve", n, err0, err1)
    return CalibrationResult(
        True,
        "ok",
        n,
        err0,
        err1,
        offset=tuple(float(v) for v in offset),  # type: ignore[arg-type]
        scale=tuple(float(v) for v in scale),  # type: ignore[arg-type]
    )


def calibrate(
    rec: AccelRecording, cfg: CalibrationConfig
) -> tuple[AccelRecording, CalibrationResult]:
    """Fit and (if the fit is trustworthy) apply calibration. Never makes the data worse."""
    if not cfg.enabled:
        res = CalibrationResult(False, "disabled", 0, float("nan"), float("nan"))
        return rec, res
    res = fit_calibration(stationary_means(rec.data, cfg), cfg)
    if not res.applied:
        return rec.with_data(rec.data, calibration=res.as_dict()), res
    data = rec.data.copy()
    for k, axis in enumerate(AXES):
        data[axis] = res.offset[k] + res.scale[k] * data[axis]
    return rec.with_data(data, calibration=res.as_dict()), res
