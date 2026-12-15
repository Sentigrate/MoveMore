"""Online step detection with the gate and peak rules of the offline counter.

Every ``hop_s`` of new data the detector looks at the most recent ``window_s`` (10 s), resampled to
the analysis rate, band-passed, and evaluated with
:func:`~distrimuse_imu_mobility.backends.native.peak_steps.evaluate_window`, which applies the gate
and peak rules of the daily metrics. Filtering differs: each window is band-passed on its own,
where the offline counter filters whole contiguous segments. Only peaks inside a *stable zone*
(``guard_s`` away from the window end, where zero-phase filtering has edge effects) are emitted,
each exactly once. Latency is therefore ≈ ``guard_s + hop_s`` (≈ 3 s): a step appears on screen
about three seconds after it.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
from scipy.signal import sosfiltfilt

from distrimuse_imu_mobility.backends.native.peak_steps import bandpass_sos, evaluate_window
from distrimuse_imu_mobility.config import StepsConfig


@dataclass(frozen=True)
class StepEvent:
    t_us: int  # local wall-clock µs (same timeline as the input)


@dataclass(frozen=True)
class GateState:
    t_us: int  # end of the evaluated window
    walking: bool
    std_g: float
    regularity: float


class OnlineStepDetector:
    def __init__(
        self, cfg: StepsConfig, fs: float = 50.0, hop_s: float = 1.0, guard_s: float = 2.0
    ) -> None:
        self.cfg, self.fs = cfg, fs
        self.window_s, self.hop_s, self.guard_s = cfg.window_s, hop_s, guard_s
        self.sos = bandpass_sos(fs, cfg)
        self._t: deque[np.ndarray] = deque()
        self._m: deque[np.ndarray] = deque()
        self._next_eval_us: int | None = None
        self._last_step_us: int = -(1 << 62)
        self.total_steps = 0

    def reset(self) -> None:
        """Forget buffered signal (after a stream break); the step total is kept."""
        self._t.clear()
        self._m.clear()
        self._next_eval_us = None

    def push(self, t_us: np.ndarray, acc_g: np.ndarray) -> tuple[list[StepEvent], list[GateState]]:
        """Feed samples (any rate); returns newly confirmed steps and gate evaluations."""
        self._t.append(np.asarray(t_us, dtype=np.int64))
        self._m.append(np.linalg.norm(acc_g, axis=1))
        now = int(self._t[-1][-1])
        horizon = now - int((self.window_s + self.guard_s + 2) * 1e6)
        while len(self._t) > 1 and self._t[0][-1] < horizon:
            self._t.popleft()
            self._m.popleft()
        if self._next_eval_us is None:
            self._next_eval_us = int(self._t[0][0] + self.window_s * 1e6)
        steps: list[StepEvent] = []
        gates: list[GateState] = []
        while now >= self._next_eval_us:
            s, g = self._evaluate(self._next_eval_us)
            steps += s
            if g is not None:
                gates.append(g)
            self._next_eval_us += int(self.hop_s * 1e6)
        return steps, gates

    def _evaluate(self, end_us: int) -> tuple[list[StepEvent], GateState | None]:
        t = np.concatenate(self._t)
        m = np.concatenate(self._m)
        start_us = end_us - int(self.window_s * 1e6)
        sel = (t >= start_us) & (t <= end_us)
        if sel.sum() < 0.9 * self.window_s * 20:  # too little data (gap) → skip this hop
            return [], None
        grid = start_us + np.arange(int(self.window_s * self.fs)) * (1e6 / self.fs)
        x = np.interp(grid, t[sel], m[sel])
        x = sosfiltfilt(self.sos, x)
        dec = evaluate_window(x, self.fs, self.cfg)
        gate = GateState(end_us, dec.walking, dec.std_g, dec.regularity)
        if not dec.walking or len(dec.peaks) == 0:
            return [], gate
        zone_hi = end_us - int(self.guard_s * 1e6)
        zone_lo = zone_hi - int(self.hop_s * 1e6)
        min_gap = int(self.cfg.min_peak_distance_s * 1e6)
        events = []
        for p in dec.peaks:
            tp = int(grid[p])
            if zone_lo <= tp < zone_hi and tp - self._last_step_us >= min_gap:
                events.append(StepEvent(tp))
                self._last_step_us = tp
        self.total_steps += len(events)
        return events, gate
