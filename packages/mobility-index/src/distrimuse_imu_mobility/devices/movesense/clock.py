"""Map the Movesense relative millisecond clock to UTC and detect stream breaks.

Preferred anchor: ``/Time/Detailed`` (sensor UTC and relative time at the same instant; the
host sets the sensor's UTC right before reading it). Fallback: the host clock at the first batch.

A *break* is a gap or a rewind in sensor time (packet loss, reconnect, sensor reboot). Breaks are
reported so downstream online detectors can reset, and so recordings keep honest gap markers.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from distrimuse_imu_mobility.devices.movesense.gsp import DetailedTime

#: Jumps larger than this (ms) between consecutive packets count as a break.
BREAK_TOLERANCE_MS = 50.0


@dataclass
class TimedSamples:
    """Samples with absolute UTC times (µs since epoch), acc in **g**, gyro in deg/s."""

    t_utc_us: np.ndarray  # (n,) int64
    acc_g: np.ndarray  # (n, 3)
    gyr_dps: np.ndarray  # (n, 3)
    session_break: bool = False


@dataclass
class SensorClock:
    rate_hz: float
    epoch0_us: int | None = None  # UTC µs of sensor relative time 0
    anchored_by: str = "none"
    _expected_next_ms: float | None = field(default=None, repr=False)
    breaks: int = 0

    def anchor_detailed(self, dt: DetailedTime) -> None:
        self.epoch0_us = dt.epoch_of_relative_zero_us
        self.anchored_by = "sensor_utc"

    def _anchor_host(self, t0_ms: int) -> None:
        self.epoch0_us = int(time.time() * 1e6) - t0_ms * 1000
        self.anchored_by = "host_clock"

    def stamp(self, t0_ms: int, n: int) -> tuple[np.ndarray, bool]:
        """UTC µs for the ``n`` samples starting at sensor time ``t0_ms``; and whether a break
        happened before this packet."""
        period_ms = 1000.0 / self.rate_hz
        brk = False
        if self._expected_next_ms is not None:
            drift = t0_ms - self._expected_next_ms
            if drift < -BREAK_TOLERANCE_MS:  # sensor clock went backwards: reboot → re-anchor
                brk = True
                if self.anchored_by == "host_clock":
                    self._anchor_host(t0_ms)
            elif drift > BREAK_TOLERANCE_MS:
                brk = True
        if self.epoch0_us is None:
            self._anchor_host(t0_ms)
        self._expected_next_ms = t0_ms + n * period_ms
        if brk:
            self.breaks += 1
        assert self.epoch0_us is not None
        rel_us = (t0_ms + np.arange(n) * period_ms) * 1000.0
        return (self.epoch0_us + np.round(rel_us)).astype(np.int64), brk

    def reset_continuity(self) -> None:
        """Call on reconnect: the next packet starts a new segment (no false 'gap' warning)."""
        self._expected_next_ms = None


def host_timezone() -> str:
    """IANA name of the host timezone (e.g. ``Europe/Brussels``), ``UTC`` if unknown."""
    tz = os.environ.get("TZ")
    if tz:
        return tz
    try:
        target = Path(os.path.realpath("/etc/localtime"))
        parts = target.parts
        if "zoneinfo" in parts:
            return "/".join(parts[parts.index("zoneinfo") + 1 :])
    except OSError:
        pass
    return "UTC"
