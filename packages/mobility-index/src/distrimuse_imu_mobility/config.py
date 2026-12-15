"""Typed configuration for every metric threshold.

The single source of truth is ``configs/metrics.yaml``. It is parsed into frozen pydantic models
so a typo in a key fails loudly at load time instead of silently falling back to a default.
"""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = (
    REPO_ROOT / "configs" / "metrics.yaml"
    if (REPO_ROOT / "configs" / "metrics.yaml").exists()
    else Path(str(files("distrimuse_imu_mobility").joinpath("resources/metrics.yaml")))
)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CalibrationConfig(_Frozen):
    enabled: bool = True
    window_s: float = 10.0
    stationary_std_g: float = 0.013
    min_stationary_windows: int = 50
    min_axis_coverage_g: float = 0.3
    max_iter: int = 1000
    tol: float = 1e-10
    max_final_error_g: float = 0.01


class PreprocessingConfig(_Frozen):
    resample_hz: float = 50.0
    calibration: CalibrationConfig = CalibrationConfig()


class WearConfig(_Frozen):
    window_min: float = 60.0
    step_min: float = 15.0
    std_threshold_g: float = 0.013
    range_threshold_g: float = 0.050
    min_axes: int = Field(2, ge=1, le=3)
    min_wear_hours_per_day: float = 16.0
    min_valid_days: int = 3


class EpochConfig(_Frozen):
    minute_s: float = 60.0
    fine_s: float = 5.0


class VolumeConfig(_Frozen):
    light_mg: float = 45.0
    mvpa_mg: float = 100.0

    @model_validator(mode="after")
    def _ordered(self) -> VolumeConfig:
        if not self.light_mg < self.mvpa_mg:
            raise ValueError("volume.light_mg must be below volume.mvpa_mg")
        return self


class StepsConfig(_Frozen):
    backend: Literal["native", "stepcount", "learned"] = "native"
    learned_model: str | None = None  # path to an imu-fm ONNX export (backend: learned)
    window_s: float = 10.0
    bandpass_hz: tuple[float, float] = (0.5, 3.0)
    filter_order: int = 4
    min_std_g: float = 0.025
    min_regularity: float = 0.35
    step_freq_hz: tuple[float, float] = (1.0, 3.0)
    min_peak_distance_s: float = 0.3
    peak_prominence_std: float = 0.5
    peak_cadence_top_minutes: int = 30


class BoutsConfig(_Frozen):
    max_gap_s: float = 10.0
    min_bout_s: float = 10.0
    long_bout_thresholds_s: tuple[float, ...] = (60.0, 300.0)


class FragmentationConfig(_Frozen):
    active_threshold_mg: float = 45.0
    min_bout_min: int = 1


class CircadianConfig(_Frozen):
    min_days: int = 7
    bin_min: int = 60
    m10_hours: int = 10
    l5_hours: int = 5


class SleepConfig(_Frozen):
    backend: Literal["native", "asleep"] = "native"
    day_start_hour: int = 12
    min_window_hours: float = 18.0
    angle_median_window_min: float = 5.0
    percentile: float = 10.0
    percentile_multiplier: float = 15.0
    threshold_bounds_deg: tuple[float, float] = (0.13, 0.50)
    min_block_min: float = 30.0
    max_gap_min: float = 60.0
    sustained_inactivity_deg: float = 5.0
    sustained_inactivity_min: float = 5.0
    min_awakening_min: float = 1.0


class NocturnalConfig(_Frozen):
    night_hours: tuple[int, int] = (0, 6)
    movement_epoch_s: float = 1.0
    movement_angle_deg: float = 15.0
    movement_enmo_mg: float = 100.0
    min_event_gap_s: float = 3.0
    restless_turn_count: int = 5
    restless_window_s: float = 60.0
    bed_exit_min_walk_s: float = 30.0


class ComponentSpec(_Frozen):
    domain: str
    sign: Literal[1, -1]


class AlertConfig(_Frozen):
    z_threshold: float = -1.5
    persistence_days: int = 3


class TrendConfig(_Frozen):
    window_days: int = 30
    min_relative_change: float = 0.05
    max_p_value: float = 0.05
    min_persistence_days: int = 14


class IndexConfig(_Frozen):
    baseline_days: int = 28
    min_baseline_days: int = 7
    provisional_min_days: int = 3
    z_clip: float = 3.0
    components: dict[str, ComponentSpec]
    domain_weights: dict[str, float]
    alert: AlertConfig = AlertConfig()
    trend: TrendConfig = TrendConfig()

    @model_validator(mode="after")
    def _domains_have_weights(self) -> IndexConfig:
        missing = {c.domain for c in self.components.values()} - set(self.domain_weights)
        if missing:
            raise ValueError(f"index.domain_weights is missing domains: {sorted(missing)}")
        return self


class MetricsConfig(_Frozen):
    version: str
    preprocessing: PreprocessingConfig = PreprocessingConfig()
    wear: WearConfig = WearConfig()
    epochs: EpochConfig = EpochConfig()
    volume: VolumeConfig = VolumeConfig()
    steps: StepsConfig = StepsConfig()
    bouts: BoutsConfig = BoutsConfig()
    fragmentation: FragmentationConfig = FragmentationConfig()
    circadian: CircadianConfig = CircadianConfig()
    sleep: SleepConfig = SleepConfig()
    nocturnal: NocturnalConfig = NocturnalConfig()
    index: IndexConfig


def load_config(path: str | Path | None = None) -> MetricsConfig:
    """Load and validate the metrics config (defaults to ``configs/metrics.yaml``)."""
    cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with cfg_path.open() as fh:
        raw = yaml.safe_load(fh)
    return MetricsConfig.model_validate(raw)
