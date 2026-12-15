"""The canonical input contract every dataset adapter must produce.

An :class:`AccelRecording` is one continuous (possibly gappy) wrist recording of one subject:

* ``data`` — DataFrame with columns ``x, y, z`` in **g**, indexed by a **tz-naive local wall-clock**
  ``DatetimeIndex``. Local time matters: circadian metrics, sleep windows and the 00:00–06:00 night
  index are all defined on the resident's clock, not UTC.
* ``fs`` — nominal sampling rate in Hz.

Units are checked on construction: a median vector magnitude far from 1 g almost always means
m/s² slipped through (the internal Movesense data is stored in m/s²).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

AXES = ("x", "y", "z")


class SchemaError(ValueError):
    """Raised when a recording violates the input contract."""


@dataclass(frozen=True)
class AccelRecording:
    data: pd.DataFrame
    fs: float
    subject_id: str
    source: str = "unknown"
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        validate_frame(self.data, self.fs)

    @property
    def duration_s(self) -> float:
        if len(self.data) < 2:
            return 0.0
        return float((self.data.index[-1] - self.data.index[0]).total_seconds())

    def with_data(self, data: pd.DataFrame, fs: float | None = None, **meta: Any) -> AccelRecording:
        """Return a copy with new samples (and optionally a new rate), merging ``meta``."""
        return AccelRecording(
            data=data,
            fs=self.fs if fs is None else fs,
            subject_id=self.subject_id,
            source=self.source,
            meta={**self.meta, **meta},
        )


def validate_frame(data: pd.DataFrame, fs: float) -> None:
    """Check columns, index, finiteness and units. Raises :class:`SchemaError`."""
    missing = [a for a in AXES if a not in data.columns]
    if missing:
        raise SchemaError(f"missing axis columns {missing}; expected {AXES}")
    if not isinstance(data.index, pd.DatetimeIndex):
        raise SchemaError("index must be a DatetimeIndex")
    if data.index.tz is not None:
        raise SchemaError("index must be tz-naive local wall-clock time (convert with tz_convert)")
    if not data.index.is_monotonic_increasing:
        raise SchemaError("index must be sorted in time")
    if fs <= 0:
        raise SchemaError(f"fs must be positive, got {fs}")
    if data.empty:
        return
    values = data[list(AXES)].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise SchemaError("axis values contain NaN or inf")
    median_mag = float(np.median(np.linalg.norm(values, axis=1)))
    if not 0.5 < median_mag < 2.0:
        raise SchemaError(
            f"median |a| = {median_mag:.2f}; expected ≈1 g. Is the input in m/s² instead of g?"
        )


def epoch_ns(index: pd.DatetimeIndex) -> np.ndarray:
    """Nanoseconds since the Unix epoch, independent of the index's storage unit.

    pandas ≥ 2 may store timestamps as ``datetime64[us]``; ``asi8`` then returns microseconds.
    """
    return index.as_unit("ns").asi8
