"""The stream engine: one source in, detectors in the middle, typed events out to many clients.

Event types (JSON-serialisable dicts; ``t`` is local wall-clock in **ms**, as if UTC)::

    samples   {t, mag, x, y, z: [...]}     decimated to ≈26 Hz, flushed every 100 ms
    step      {t, n}                                                   one per detected step
    bout_start{t}            bout_end {t, start, duration_s, steps, cadence_spm}
    posture   {t, delta_deg} restless {t, count}
    state     {t, live: {...}, steps, rate_hz, recording}               once per second
    status    {state, info}                                            source lifecycle

Clients subscribe to a bounded queue; when a slow client falls behind, its oldest events are
dropped rather than stalling the stream (the same back-pressure rule as the DistriMuSe demo).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from distrimuse_imu_mobility.config import MetricsConfig
from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples
from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter
from distrimuse_imu_mobility.streaming.online_metrics import LiveMetrics
from distrimuse_imu_mobility.streaming.sources import Chunk
from distrimuse_imu_mobility.streaming.steps_online import OnlineStepDetector

log = logging.getLogger(__name__)
Event = dict[str, Any]

PLOT_HZ = 26.0
SNAPSHOT_S = 30.0
MAX_LOG = 200


class Source(Protocol):
    label: str

    def stream(self, status: Any) -> Any: ...


class StreamEngine:
    def __init__(self, cfg: MetricsConfig, queue_size: int = 512) -> None:
        self.cfg = cfg
        self.queue_size = queue_size
        self._subs: set[asyncio.Queue[Event]] = set()
        self._task: asyncio.Task[None] | None = None
        self._source: Source | None = None
        self._writer: RecordingWriter | None = None
        self._reset_state()

    # --- lifecycle -----------------------------------------------------------------------------

    def _reset_state(self) -> None:
        self.detector = OnlineStepDetector(self.cfg.steps)
        self.live = LiveMetrics(self.cfg)
        self.status: Event = {"type": "status", "state": "idle", "info": {}}
        self._plot: deque[tuple[float, float, float, float, float]] = deque()
        self._pending: list[tuple[float, float, float, float, float]] = []
        self._log: deque[Event] = deque(maxlen=MAX_LOG)
        self._last_flush = 0.0
        self._last_state_s = 0
        self._decim_carry = 0.0
        self._rate_n = 0
        self._rate_t = time.monotonic()
        self.rate_hz = 0.0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, source: Source, record_to: Path | None = None) -> None:
        await self.stop()
        self._reset_state()
        self._source = source
        if record_to is not None:
            self._writer = RecordingWriter(record_to, source.label, 104.0)
        self._task = asyncio.create_task(self._run(source))

    async def stop(self) -> None:
        if self._source is not None and hasattr(self._source, "stop_event"):
            self._source.stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        self._task = None
        if self._writer is not None:
            self._writer.close()
            self._writer = None
        if self.status.get("state") not in ("idle", "finished"):
            self._set_status("stopped", {})

    # --- pub/sub ---------------------------------------------------------------------------------

    def subscribe(self) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=self.queue_size)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[Event]) -> None:
        self._subs.discard(q)

    def _publish(self, ev: Event) -> None:
        if ev["type"] not in ("samples", "state"):
            self._log.append(ev)
        for q in list(self._subs):
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(ev)

    def snapshot(self) -> Event:
        plot = np.array(self._plot) if self._plot else np.zeros((0, 5))
        return {
            "type": "snapshot",
            "status": self.status,
            "samples": {
                k: plot[:, i].round(4).tolist() for i, k in enumerate(["t", "mag", "x", "y", "z"])
            },
            "events": list(self._log)[-80:],
            "state": self._state_event(),
        }

    # --- processing ------------------------------------------------------------------------------

    def _set_status(self, state: str, info: dict[str, object]) -> None:
        self.status = {"type": "status", "state": state, "info": info}
        self._publish(self.status)

    async def _run(self, source: Source) -> None:
        try:
            async for chunk in source.stream(self._set_status):
                self.process(chunk)
            self._flush_samples(force=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("stream failed")
            self._set_status("error", {"error": str(exc)})

    def process(self, c: Chunk) -> None:
        """Feed one chunk through detectors, recorder and fan-out (synchronous, testable)."""
        if c.session_break:
            self.detector.reset()
        if self._writer is not None:
            self._writer.write(TimedSamples(c.t_utc_us, c.acc_g, c.gyr_dps, c.session_break))
        steps, gates = self.detector.push(c.t_local_us, c.acc_g)
        self.live.on_steps(steps)
        events = self.live.on_gates(gates) + self.live.on_samples(c.t_local_us, c.acc_g)
        first_n = self.detector.total_steps - len(steps) + 1
        for i, s in enumerate(steps):
            self._publish({"type": "step", "t": s.t_us / 1000, "n": first_n + i})
        for ev in events:
            ev = dict(ev)
            ev["t"] = ev.pop("t_us") / 1000
            if "start_us" in ev:
                ev["start"] = ev.pop("start_us") / 1000
            self._publish(ev)
        self._decimate(c)
        self._rate_n += len(c.t_local_us)
        now = time.monotonic()
        if now - self._rate_t >= 2.0:
            self.rate_hz = self._rate_n / (now - self._rate_t)
            self._rate_n, self._rate_t = 0, now
        self._flush_samples()
        sec = int(c.t_local_us[-1] // 1_000_000)
        if sec != self._last_state_s:
            self._last_state_s = sec
            self._publish(self._state_event())

    def _decimate(self, c: Chunk) -> None:
        if len(c.t_local_us) < 2:
            fs = 104.0
        else:
            fs = 1e6 / max(np.median(np.diff(c.t_local_us)), 1.0)
        step = max(fs / PLOT_HZ, 1.0)
        mag = np.linalg.norm(c.acc_g, axis=1)
        pos = self._decim_carry
        while pos < len(mag):
            i = int(pos)
            self._pending.append((c.t_local_us[i] / 1000, mag[i], *c.acc_g[i]))
            pos += step
        self._decim_carry = pos - len(mag)

    def _flush_samples(self, force: bool = False) -> None:
        now = time.monotonic()
        if not self._pending or (not force and now - self._last_flush < 0.1):
            return
        self._last_flush = now
        rows = self._pending
        self._pending = []
        self._plot.extend(rows)
        horizon = rows[-1][0] - SNAPSHOT_S * 1000
        while self._plot and self._plot[0][0] < horizon:
            self._plot.popleft()
        arr = np.array(rows)
        self._publish(
            {
                "type": "samples",
                **{
                    k: arr[:, i].round(4).tolist()
                    for i, k in enumerate(["t", "mag", "x", "y", "z"])
                },
            }
        )

    def _state_event(self) -> Event:
        now_us = int(self._plot[-1][0] * 1000) if self._plot else 0
        return {
            "type": "state",
            "t": now_us / 1000,
            "live": self.live.snapshot(now_us),
            "steps": self.detector.total_steps,
            "rate_hz": round(self.rate_hz, 1),
            "recording": None if self._writer is None else str(self._writer.folder),
            "source": getattr(self._source, "label", None),
        }
