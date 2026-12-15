"""Per-second live state and discrete events for the streaming dashboard.

Consumes steps and gate decisions from :class:`OnlineStepDetector` plus raw samples, and produces:

* rolling values: ENMO (1 s and 60 s), intensity band, z-angle, cadence (last 60 s), activity state
* events: ``bout_start`` / ``bout_end`` (same merge/min-length rules as metric 3), ``posture``
  (z-angle change > ``movement_angle_deg`` between 1 s epochs while not walking), ``restless``
  (≥ ``restless_turn_count`` posture events within ``restless_window_s``)

Everything is keyed on the input timeline (local wall-clock µs), so replays at ×10 behave exactly
like real time.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from distrimuse_imu_mobility import epochs
from distrimuse_imu_mobility.config import MetricsConfig
from distrimuse_imu_mobility.streaming.steps_online import GateState, StepEvent

Event = dict[str, Any]


@dataclass
class _Bout:
    """A bout is timed by its first and last detected step; the 10 s gate only opens/closes it."""

    first_step_us: int
    last_step_us: int
    last_walk_us: int
    steps: int = 0


@dataclass
class LiveMetrics:
    cfg: MetricsConfig
    enmo_1s_mg: float = 0.0
    enmo_60s_mg: float = 0.0
    anglez_deg: float = 0.0
    cadence_spm: float = 0.0
    state: str = "unknown"
    still_since_us: int | None = None
    walking: bool = False
    bouts_today: int = 0
    _sec_buf: list[np.ndarray] = field(default_factory=list)
    _sec_start_us: int | None = None
    _enmo_hist: deque[tuple[int, float]] = field(default_factory=deque)
    _step_times: deque[int] = field(default_factory=deque)
    _posture_times: deque[int] = field(default_factory=deque)
    _bout: _Bout | None = None
    _bout_announced: bool = False
    _last_restless_us: int = -(1 << 62)
    _prev_angle: float | None = None

    # --- inputs -------------------------------------------------------------------------------

    def on_samples(self, t_us: np.ndarray, acc_g: np.ndarray) -> list[Event]:
        """Aggregate into 1 s epochs; returns posture/restless events for completed seconds."""
        events: list[Event] = []
        block = np.column_stack([t_us, acc_g])
        if self._sec_start_us is None:
            self._sec_start_us = int(t_us[0] // 1_000_000 * 1_000_000)
        self._sec_buf.append(block)
        while self._sec_buf and t_us[-1] >= self._sec_start_us + 1_000_000:
            allb = np.vstack(self._sec_buf)
            end = self._sec_start_us + 1_000_000
            sec, rest = allb[allb[:, 0] < end], allb[allb[:, 0] >= end]
            self._sec_buf = [rest] if len(rest) else []
            if len(sec):
                events += self._close_second(end, sec[:, 1:4])
            self._sec_start_us = end
        return events

    def on_steps(self, steps: list[StepEvent]) -> None:
        for s in steps:
            self._step_times.append(s.t_us)
            if self._bout is not None:
                self._bout.steps += 1
                self._bout.last_step_us = s.t_us

    def on_gates(self, gates: list[GateState]) -> list[Event]:
        events: list[Event] = []
        b = self.cfg.bouts
        for g in gates:
            self.walking = g.walking
            if g.walking:
                if self._bout is None:
                    since = g.t_us - int(self.cfg.steps.window_s * 1e6)
                    recent = [t for t in self._step_times if t >= since]
                    first = recent[0] if recent else g.t_us
                    last = recent[-1] if recent else g.t_us
                    self._bout = _Bout(first, last, g.t_us, steps=len(recent))
                    self._bout_announced = False
                self._bout.last_walk_us = g.t_us
                dur = (self._bout.last_step_us - self._bout.first_step_us) / 1e6
                if not self._bout_announced and dur >= b.min_bout_s:
                    self._bout_announced = True
                    events.append({"type": "bout_start", "t_us": self._bout.first_step_us})
            elif self._bout is not None and (g.t_us - self._bout.last_walk_us) / 1e6 > b.max_gap_s:
                events += self._end_bout()
        return events

    # --- internals ------------------------------------------------------------------------------

    def _end_bout(self) -> list[Event]:
        bout, self._bout = self._bout, None
        announced, self._bout_announced = self._bout_announced, False
        if bout is None or not announced:
            return []
        dur = (bout.last_step_us - bout.first_step_us) / 1e6
        self.bouts_today += 1
        return [
            {
                "type": "bout_end",
                "t_us": bout.last_step_us,
                "start_us": bout.first_step_us,
                "duration_s": round(dur, 1),
                "steps": bout.steps,
                "cadence_spm": round(bout.steps * 60 / dur, 1) if dur > 0 else 0.0,
            }
        ]

    def _close_second(self, end_us: int, acc: np.ndarray) -> list[Event]:
        events: list[Event] = []
        enmo = float(epochs.enmo_g(acc).mean() * 1000)
        angle = float(epochs.anglez_deg(acc.mean(axis=0, keepdims=True))[0])
        self.enmo_1s_mg, self.anglez_deg = enmo, angle
        self._enmo_hist.append((end_us, enmo))
        while self._enmo_hist and self._enmo_hist[0][0] < end_us - 60_000_000:
            self._enmo_hist.popleft()
        self.enmo_60s_mg = float(np.mean([e for _, e in self._enmo_hist]))
        while self._step_times and self._step_times[0] < end_us - 60_000_000:
            self._step_times.popleft()
        self.cadence_spm = float(len(self._step_times))

        noc = self.cfg.nocturnal
        if (
            self._prev_angle is not None
            and not self.walking
            and abs(angle - self._prev_angle) > noc.movement_angle_deg
        ):
            self._posture_times.append(end_us)
            events.append(
                {"type": "posture", "t_us": end_us, "delta_deg": round(angle - self._prev_angle, 1)}
            )
            window = int(noc.restless_window_s * 1e6)
            while self._posture_times and self._posture_times[0] < end_us - window:
                self._posture_times.popleft()
            if (
                len(self._posture_times) >= noc.restless_turn_count
                and end_us - self._last_restless_us > window
            ):
                self._last_restless_us = end_us
                events.append(
                    {"type": "restless", "t_us": end_us, "count": len(self._posture_times)}
                )
        self._prev_angle = angle

        vol = self.cfg.volume
        if self.walking:
            state = "walking"
        elif self.enmo_60s_mg >= vol.mvpa_mg:
            state = "vigorous"
        elif enmo >= vol.light_mg or self.enmo_60s_mg >= vol.light_mg:
            state = "active"
        else:
            state = "still"
        if state == "still":
            self.still_since_us = self.still_since_us or end_us
        else:
            self.still_since_us = None
        self.state = state
        return events

    def snapshot(self, now_us: int) -> dict[str, Any]:
        still_min = (now_us - self.still_since_us) / 60e6 if self.still_since_us else 0.0
        bout_s = (now_us - self._bout.first_step_us) / 1e6 if self._bout else 0.0
        band = (
            "sedentary"
            if self.enmo_60s_mg < self.cfg.volume.light_mg
            else "light"
            if self.enmo_60s_mg < self.cfg.volume.mvpa_mg
            else "MVPA"
        )
        return {
            "state": self.state,
            "walking": self.walking,
            "enmo_1s_mg": round(self.enmo_1s_mg, 1),
            "enmo_60s_mg": round(self.enmo_60s_mg, 1),
            "band": band,
            "anglez_deg": round(self.anglez_deg, 1),
            "cadence_spm": self.cadence_spm,
            "still_min": round(still_min, 1),
            "bout_s": round(bout_s, 1),
            "bouts": self.bouts_today,
        }
