"""Crash-safe multi-day recording format, written by ``imm-record`` and the live dashboard.

Folder layout::

    recordings/<name>/
        session.json                       device, timezone, start/stop, gaps, sample counts
        samples-20261004T09.parquet        one compacted file per hour
        parts/samples-20261004T10-0007.parquet   ≤ 60 s chunks of the current hour

Columns: ``time_utc_ns`` (int64), ``acc_x/y/z`` (g, float32), ``gyr_x/y/z`` (deg/s, float32).
A crash loses at most one flush interval; leftover parts are read like hours, and compacted on
the next start. Times are stored in UTC; readers convert to the session's local timezone.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples, host_timezone
from distrimuse_imu_mobility.io.base import first_pass
from distrimuse_imu_mobility.schema import AccelRecording

COLUMNS = ["time_utc_ns", "acc_x", "acc_y", "acc_z", "gyr_x", "gyr_y", "gyr_z"]


@dataclass
class SessionInfo:
    device: str
    sample_rate_hz: float
    timezone: str = field(default_factory=host_timezone)
    started_utc: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    last_sample_utc: str | None = None
    samples: int = 0
    gaps: list[list[str]] = field(default_factory=list)  # [[from_utc, to_utc], …]
    clock: str = "unknown"
    format_version: int = 1


def _write_parquet(frame: pd.DataFrame, path: Path) -> None:
    """zstd + byte-stream-split floats + delta-encoded time: ≈2–3× smaller than the defaults."""
    floats = [c for c in COLUMNS[1:] if c in frame.columns]
    frame.to_parquet(
        path,
        index=False,
        compression="zstd",
        use_dictionary=False,
        use_byte_stream_split=floats,
        column_encoding={"time_utc_ns": "DELTA_BINARY_PACKED"},
    )


def _hour_key(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, UTC).strftime("%Y%m%dT%H")


class RecordingWriter:
    """Buffer samples and flush them as small parquet parts; compact parts into hourly files."""

    def __init__(
        self, folder: str | Path, device: str, sample_rate_hz: float, flush_every_s: float = 60.0
    ) -> None:
        self.folder = Path(folder)
        self.parts = self.folder / "parts"
        self.parts.mkdir(parents=True, exist_ok=True)
        self.flush_every_s = flush_every_s
        meta = self.folder / "session.json"
        if meta.exists():  # resume an interrupted recording into the same folder
            self.info = SessionInfo(**json.loads(meta.read_text()))
        else:
            self.info = SessionInfo(device=device, sample_rate_hz=sample_rate_hz)
        self._buf: list[np.ndarray] = []
        self._buf_first_ns: int | None = None
        self._seq = len(list(self.parts.glob("*.parquet")))
        # on resume, continue from the previous data so the time in between is recorded as a gap
        self._last_ns: int | None = (
            int(datetime.fromisoformat(self.info.last_sample_utc).timestamp() * 1e9)
            if self.info.last_sample_utc
            else None
        )
        self.compact(keep_current_hour=False)
        self._write_meta()

    def write(self, s: TimedSamples) -> None:
        t_ns = s.t_utc_us.astype(np.int64) * 1000
        forward = self._last_ns is not None and t_ns[0] > self._last_ns
        if (
            self._last_ns is not None
            and forward
            and (s.session_break or t_ns[0] - self._last_ns > 1e9)
        ):
            self.info.gaps.append([_iso(self._last_ns), _iso(int(t_ns[0]))])
        for i in map(int, np.flatnonzero(np.diff(t_ns) > 1_000_000_000)):  # a gap inside this block
            self.info.gaps.append([_iso(int(t_ns[i])), _iso(int(t_ns[i + 1]))])
        block = np.column_stack([t_ns, s.acc_g, s.gyr_dps])
        self._buf.append(block)
        self._last_ns = int(t_ns[-1])
        self.info.samples += len(t_ns)
        if self._buf_first_ns is None:
            self._buf_first_ns = int(t_ns[0])
        if (t_ns[-1] - self._buf_first_ns) / 1e9 >= self.flush_every_s or _hour_key(
            int(t_ns[-1])
        ) != _hour_key(self._buf_first_ns):
            self.flush()

    def flush(self) -> None:
        if not self._buf:
            return
        block = np.vstack(self._buf)
        frame = pd.DataFrame(block[:, 1:].astype(np.float32), columns=COLUMNS[1:])
        frame.insert(0, "time_utc_ns", block[:, 0].astype(np.int64))
        for hour, part in frame.groupby(frame["time_utc_ns"].map(_hour_key)):
            path = self.parts / f"samples-{hour}-{self._seq:05d}.parquet"
            _write_parquet(part, path)
            self._seq += 1
        self._buf, self._buf_first_ns = [], None
        last = int(block[-1, 0])
        have = self.info.last_sample_utc
        if not have or datetime.fromisoformat(have).timestamp() * 1e9 < last:
            self.info.last_sample_utc = _iso(last)
        self._write_meta()
        self.compact(keep_current_hour=True)

    def _stored_files(self) -> list[Path]:
        return [
            *sorted(self.folder.glob("samples-*.parquet")),
            *sorted(self.parts.glob("*.parquet")),
        ]

    def remove_range(self, t0_ns: int, t1_ns: int) -> int:
        """Delete stored samples with ``t0_ns ≤ t ≤ t1_ns``; returns how many.

        For a log that was downloaded again after growing: the new download replaces its span, so
        the same moments are never stored twice (with slightly different timestamps). Gaps lying
        wholly inside the span are dropped (the rewrite finds them again), and the write cursor
        moves to the last sample before the span so the new data's start is judged against it.
        """
        self.flush()
        removed, before = 0, None
        for path in self._stored_files():
            frame = pd.read_parquet(path)
            t = frame["time_utc_ns"].to_numpy()
            drop = (t >= t0_ns) & (t <= t1_ns)
            earlier = t[t < t0_ns]
            if earlier.size:
                before = max(before or 0, int(earlier.max()))
            if not drop.any():
                continue
            removed += int(drop.sum())
            if drop.all():
                path.unlink()
            else:
                tmp = path.with_suffix(".tmp")
                _write_parquet(frame[~drop], tmp)
                tmp.replace(path)

        def inside(gap: list[str]) -> bool:
            a, b = (datetime.fromisoformat(x).timestamp() * 1e9 for x in gap)
            return t0_ns <= a and b <= t1_ns

        self.info.gaps = [g for g in self.info.gaps if not inside(g)]
        self.info.samples -= removed
        self._last_ns = before
        self._write_meta()
        return removed

    def compact(self, keep_current_hour: bool = True) -> None:
        """Merge parts of finished hours into ``samples-<hour>.parquet``."""
        current = _hour_key(self._last_ns) if (keep_current_hour and self._last_ns) else None
        by_hour: dict[str, list[Path]] = {}
        for p in sorted(self.parts.glob("samples-*.parquet")):
            by_hour.setdefault(p.stem.split("-")[1], []).append(p)
        for hour, paths in by_hour.items():
            if hour == current:
                continue
            target = self.folder / f"samples-{hour}.parquet"
            frames = [pd.read_parquet(p) for p in paths]
            if target.exists():
                frames.insert(0, pd.read_parquet(target))
            merged = pd.concat(frames).drop_duplicates("time_utc_ns").sort_values("time_utc_ns")
            tmp = target.with_suffix(".tmp")
            _write_parquet(merged, tmp)
            tmp.replace(target)
            for p in paths:
                p.unlink()

    def close(self) -> None:
        self.flush()
        self.compact(keep_current_hour=False)
        self._write_meta()

    def _write_meta(self) -> None:
        tmp = self.folder / "session.json.tmp"
        tmp.write_text(json.dumps(asdict(self.info), indent=2))
        tmp.replace(self.folder / "session.json")


def _iso(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, UTC).isoformat()


def is_recording_folder(path: Path) -> bool:
    return path.is_dir() and (path / "session.json").exists()


def read_recording_frame(folder: str | Path) -> tuple[pd.DataFrame, SessionInfo]:
    folder = Path(folder)
    info = SessionInfo(**json.loads((folder / "session.json").read_text()))
    files = sorted(folder.glob("samples-*.parquet")) + sorted((folder / "parts").glob("*.parquet"))
    if not files:
        raise ValueError(f"{folder} contains no samples")
    frame = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    frame = frame.drop_duplicates("time_utc_ns").sort_values("time_utc_ns")
    return frame, info


def read_recording(folder: str | Path, subject_id: str | None = None) -> AccelRecording:
    """Load a recording folder as an :class:`AccelRecording` in the session's local time."""
    frame, info = read_recording_frame(folder)
    idx = pd.to_datetime(frame["time_utc_ns"].to_numpy(), unit="ns", utc=True)
    local = idx.tz_convert(info.timezone).tz_localize(None)
    data = pd.DataFrame(
        frame[["acc_x", "acc_y", "acc_z"]].to_numpy(dtype=float),
        index=local,
        columns=["x", "y", "z"],
    )
    data = data[first_pass(data.index)]
    return AccelRecording(
        data,
        info.sample_rate_hz,
        subject_id or Path(folder).name,
        "movesense_recording",
        {"device": info.device, "timezone": info.timezone, "gaps": len(info.gaps)},
    )
