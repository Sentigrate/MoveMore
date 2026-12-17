"""Shared adapter types and dataset path resolution."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from distrimuse_imu_mobility.config import REPO_ROOT
from distrimuse_imu_mobility.schema import AccelRecording

DATASETS_CONFIG = REPO_ROOT / "configs" / "datasets.yaml"
if not DATASETS_CONFIG.exists():
    DATASETS_CONFIG = Path(
        str(files("distrimuse_imu_mobility").joinpath("resources/datasets.yaml"))
    )


@dataclass(frozen=True)
class LabelledRecording:
    """A recording plus whatever reference labels its dataset provides.

    ``labels`` is indexed like ``rec.data`` (raw sample times, before resampling) and holds
    dataset-native label columns. ``events`` holds point events such as annotated step times.
    """

    rec: AccelRecording
    labels: pd.DataFrame = field(default_factory=pd.DataFrame)
    events: dict[str, pd.DatetimeIndex] = field(default_factory=dict)


class DatasetMissing(FileNotFoundError):
    """The dataset is not on disk. Run ``imm-download <name>`` or set ``MOBILITY_DATA_<NAME>``."""


def dataset_entry(name: str) -> dict[str, str]:
    with DATASETS_CONFIG.open() as fh:
        entries: dict[str, dict[str, str]] = yaml.safe_load(fh)
    if name not in entries:
        raise KeyError(f"unknown dataset {name!r}; known: {sorted(entries)}")
    return entries[name]


def data_root() -> Path:
    """``$MOBILITY_DATA_ROOT``, or ``.local/datasets`` under the current directory."""
    return Path(os.environ.get("MOBILITY_DATA_ROOT", Path.cwd() / ".local/datasets")).expanduser()


def dataset_path(name: str, key: str = "path", must_exist: bool = True) -> Path:
    """Resolve a dataset path from ``configs/datasets.yaml``.

    Relative entries resolve against :func:`data_root`; ``MOBILITY_DATA_<NAME>`` overrides one
    dataset.
    """
    env = os.environ.get(f"MOBILITY_DATA_{name.upper()}") if key == "path" else None
    raw = env or dataset_entry(name)[key]
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (data_root() / path).resolve()
    if must_exist and not path.exists():
        raise DatasetMissing(f"{name}: {path} does not exist")
    return path


def to_local_naive(times: pd.Series | pd.DatetimeIndex, tz: str) -> pd.DatetimeIndex:
    """UTC (or tz-aware) timestamps → tz-naive local wall-clock time."""
    idx = pd.DatetimeIndex(times)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    return idx.tz_convert(tz).tz_localize(None)


def first_pass(local: pd.DatetimeIndex) -> np.ndarray:
    """Mask keeping each sample whose wall-clock time is later than every earlier sample's.

    ``local`` must be in recording (UTC) order. When the clocks go back, local time repeats an
    hour; keeping the first pass drops that repeat and exact duplicates, so the index stays
    strictly increasing instead of interleaving two hours of samples.
    """
    t = local.as_unit("ns").asi8
    if len(t) == 0:
        return np.ones(0, dtype=bool)
    previous = np.maximum.accumulate(np.concatenate([[np.iinfo(np.int64).min], t[:-1]]))
    return t > previous
