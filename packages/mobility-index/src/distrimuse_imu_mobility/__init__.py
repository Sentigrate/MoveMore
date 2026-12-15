"""Wrist-IMU mobility index: daily mobility metrics and a personal-baseline composite index."""

from importlib.metadata import version

from distrimuse_imu_mobility.config import MetricsConfig, load_config
from distrimuse_imu_mobility.devices.movesense.formats import load_any
from distrimuse_imu_mobility.pipeline import RecordingResult, compute_index, compute_recording
from distrimuse_imu_mobility.schema import AccelRecording

__version__ = version("distrimuse-imu-mobility-index")

__all__ = [
    "AccelRecording",
    "MetricsConfig",
    "RecordingResult",
    "__version__",
    "compute_index",
    "compute_recording",
    "load_any",
    "load_config",
]
