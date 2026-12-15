"""Swappable model backends behind small protocols.

``native`` uses published signal-processing algorithms; ``learned`` runs an ONNX model such as
the Sentimo student.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import pandas as pd

from distrimuse_imu_mobility.config import REPO_ROOT, MetricsConfig
from distrimuse_imu_mobility.schema import AccelRecording


class StepCounter(Protocol):
    """Window frame with ``walking`` (bool) and ``steps`` (possibly fractional expected count)."""

    name: str
    window_s: float

    def __call__(self, rec: AccelRecording) -> pd.DataFrame: ...


class NativeStepCounter:
    name = "native"

    def __init__(self, cfg: MetricsConfig) -> None:
        self._cfg = cfg.steps
        self.window_s = cfg.steps.window_s

    def __call__(self, rec: AccelRecording) -> pd.DataFrame:
        from distrimuse_imu_mobility.backends.native.peak_steps import detect_steps

        return detect_steps(rec, self._cfg)


def make_step_counter(cfg: MetricsConfig) -> StepCounter:
    """Build the step counter selected by ``cfg.steps.backend``."""
    if cfg.steps.backend == "native":
        return NativeStepCounter(cfg)
    if cfg.steps.backend == "learned":
        from distrimuse_imu_mobility.backends.learned.onnx_backend import LearnedStepCounter

        if not cfg.steps.learned_model:
            raise ValueError("steps.backend 'learned' needs steps.learned_model (ONNX path)")
        path = Path(cfg.steps.learned_model)
        return LearnedStepCounter(path if path.is_absolute() else REPO_ROOT / path)
    raise ValueError(f"unknown steps backend {cfg.steps.backend!r}")
