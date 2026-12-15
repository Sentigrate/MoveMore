"""Sample sources for the stream engine: live Movesense, file replay, and a simulator.

Every source is an async iterator of :class:`Chunk` on the **local wall-clock** timeline (µs, as if
UTC — the same convention as the rest of the repo), plus the true UTC µs for recording.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples, host_timezone


@dataclass
class Chunk:
    t_local_us: np.ndarray
    t_utc_us: np.ndarray
    acc_g: np.ndarray
    gyr_dps: np.ndarray
    session_break: bool = False


StatusFn = Callable[[str, dict[str, object]], None]


def _offset_us(utc_us: int, tz: ZoneInfo) -> int:
    off = datetime.fromtimestamp(utc_us / 1e6, tz).utcoffset()
    return int(off.total_seconds() * 1e6) if off else 0


class SimulatedSource:
    """Synthetic wrist: a loop of still → walk → gestures → lying with posture changes.

    For demos and tests without a device. Walking is a gravity vector plus an impact component at
    the step frequency and arm swing at half of it, so the real detectors see something walk-like.
    """

    SCRIPT = (("still", 20.0), ("walk", 40.0), ("gesture", 15.0), ("walk", 25.0), ("lying", 30.0))

    def __init__(
        self, fs: float = 104.0, speed: float = 1.0, seed: int = 7, cadence_spm: float = 108.0
    ) -> None:
        self.fs, self.speed = fs, speed
        self.rng = np.random.default_rng(seed)
        self.cadence = cadence_spm
        self.label = "simulator"

    def _block(
        self, kind: str, t: np.ndarray, phase0: float, gesture: tuple[float, np.ndarray]
    ) -> np.ndarray:
        n = len(t)
        g = np.tile([0.15, 0.25, 0.95], (n, 1))
        noise = self.rng.normal(0, 0.01, (n, 3))
        if kind == "walk":
            f = self.cadence / 60.0
            g[:, 2] += 0.25 * np.sin(2 * np.pi * f * t + phase0)
            g[:, 0] += 0.15 * np.sin(np.pi * f * t + phase0)
        elif kind == "gesture":
            freq, direction = gesture
            g += 0.2 * np.sin(2 * np.pi * freq * t + phase0)[:, None] * direction
        elif kind == "lying":
            g = np.tile([0.9, 0.1, -0.2], (n, 1))
            turn = (t % 10.0) < 1.2  # a posture change every 10 s → restless after 50 s
            g[turn] = [0.1, 0.9, 0.3]
            noise *= 0.3
        return g + noise

    async def stream(self, status: StatusFn) -> AsyncIterator[Chunk]:
        tz = ZoneInfo(host_timezone())
        status("streaming", {"source": self.label})
        n_chunk = 8
        t0_utc = int(time.time() * 1e6)
        k = 0
        start_wall = time.monotonic()
        while True:
            for kind, dur in self.SCRIPT:
                n_total = int(dur * self.fs)
                phase = self.rng.uniform(0, 2 * np.pi)
                gesture = (float(self.rng.uniform(0.3, 1.2)), self.rng.uniform(-1, 1, 3))
                for i in range(0, n_total, n_chunk):
                    idx = np.arange(k, k + n_chunk)
                    t_rel = idx / self.fs
                    acc = self._block(kind, np.arange(i, i + n_chunk) / self.fs, phase, gesture)
                    t_utc = t0_utc + np.round(t_rel * 1e6).astype(np.int64)
                    off = _offset_us(int(t_utc[0]), tz)
                    k += n_chunk
                    due = start_wall + (k / self.fs) / self.speed
                    delay = due - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    yield Chunk(t_utc + off, t_utc, acc, np.zeros_like(acc))


class ReplaySource:
    """Replay any recording/file supported by :func:`load_any`, paced at ``speed`` × real time."""

    def __init__(self, path: str | Path, speed: float = 1.0) -> None:
        from distrimuse_imu_mobility.devices.movesense.formats import load_any

        self.rec = load_any(path)
        self.speed = speed
        self.label = f"replay:{Path(path).name}"

    async def stream(self, status: StatusFn) -> AsyncIterator[Chunk]:
        tz = ZoneInfo(host_timezone())
        data = self.rec.data
        t_local = data.index.as_unit("us").asi8.astype(np.int64)
        acc = data[["x", "y", "z"]].to_numpy(dtype=float)
        status(
            "streaming",
            {"source": self.label, "fs": self.rec.fs, "duration_s": self.rec.duration_s},
        )
        n_chunk = max(1, round(self.rec.fs / 13))  # ≈ 13 chunks per second
        start_wall, t_first = time.monotonic(), t_local[0]
        prev_end = None
        for i in range(0, len(t_local), n_chunk):
            tl = t_local[i : i + n_chunk]
            brk = prev_end is not None and tl[0] - prev_end > 1_000_000
            prev_end = tl[-1]
            due = start_wall + (tl[-1] - t_first) / 1e6 / self.speed
            delay = due - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            utc = tl - _offset_us(int(tl[0]), tz)
            yield Chunk(tl, utc, acc[i : i + n_chunk], np.zeros((len(tl), 3)), brk)
        status("finished", {"source": self.label})


class MovesenseSource:
    """Live Bluetooth stream (needs the ``device`` extra and BLE permission)."""

    def __init__(self, serial: str | None = None, address: str | None = None) -> None:
        self.serial, self.address = serial, address
        self.label = f"movesense:{serial or address or 'auto'}"
        self.stop_event = asyncio.Event()

    async def stream(self, status: StatusFn) -> AsyncIterator[Chunk]:
        from distrimuse_imu_mobility.devices.movesense.ble import MovesenseClient

        tz = ZoneInfo(host_timezone())
        queue: asyncio.Queue[TimedSamples] = asyncio.Queue(maxsize=2000)

        def on_samples(s: TimedSamples) -> None:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(s)

        client = MovesenseClient(
            self.serial, self.address, on_status=lambda st, info: status(st, dict(info))
        )
        task = asyncio.create_task(client.run(on_samples, self.stop_event))
        try:
            while not (task.done() and queue.empty()):
                try:
                    s = await asyncio.wait_for(queue.get(), timeout=1.0)
                except TimeoutError:
                    continue
                off = _offset_us(int(s.t_utc_us[0]), tz)
                yield Chunk(s.t_utc_us + off, s.t_utc_us, s.acc_g, s.gyr_dps, s.session_break)
        finally:
            self.stop_event.set()
            await asyncio.gather(task, return_exceptions=True)
