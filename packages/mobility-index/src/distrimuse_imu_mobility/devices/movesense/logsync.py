"""Import on-device logs into a recording folder (the format ``imm-record`` writes).

Raw SBEM downloads are kept next to the recording (``raw/``), so a decoding bug can be fixed later
without re-downloading, and a small ledger (``logger_sync.json``) remembers which logs were
imported, so syncing twice never duplicates data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from distrimuse_imu_mobility.constants import GRAVITY
from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples
from distrimuse_imu_mobility.devices.movesense.gsp import LogEntry
from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter
from distrimuse_imu_mobility.devices.movesense.sbem import AccLog

LEDGER = "logger_sync.json"
CHUNK_S = 60.0  # slice a long log into one-minute writes (the writer flushes per minute)
RATE_TOLERANCE_HZ = 1.0


def log_key(serial: str, entry: LogEntry) -> str:
    """Identity of a log. Ids restart after an erase, so size and modification time are included."""
    return f"{serial}:{entry.id}:{entry.last_modified}:{entry.size}"


@dataclass
class Ledger:
    path: Path
    imported: dict[str, dict[str, object]]

    @classmethod
    def load(cls, folder: Path) -> Ledger:
        path = folder / LEDGER
        data = json.loads(path.read_text()) if path.exists() else {}
        return cls(path, data.get("imported", {}))

    def __contains__(self, key: str) -> bool:
        return key in self.imported

    def add(self, key: str, **info: object) -> None:
        self.imported[key] = info
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"imported": self.imported}, indent=2))
        tmp.replace(self.path)


def save_raw(folder: Path, serial: str, entry: LogEntry, raw: bytes) -> Path:
    path = folder / "raw" / f"{serial}-log{entry.id}-{entry.last_modified}.sbem"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def import_acc_log(log: AccLog, folder: Path, device: str) -> int:
    """Add a decoded log to the recording in ``folder``, replacing an earlier import of its span."""
    writer = RecordingWriter(folder, device, round(log.rate_hz, 3))
    try:
        have = writer.info.sample_rate_hz
        if abs(have - log.rate_hz) > RATE_TOLERANCE_HZ:
            raise ValueError(
                f"{folder} holds a {have:.1f} Hz recording but this log is {log.rate_hz:.1f} Hz; "
                "use a separate recording folder per sampling rate"
            )
        writer.info.clock = "sensor_utc_flash_log"
        # a log that grew since an earlier sync replaces its own span instead of doubling it
        writer.remove_range(int(log.t_utc_us[0]) * 1000, int(log.t_utc_us[-1]) * 1000)
        step = max(int(CHUNK_S * log.rate_hz), 1)
        for i in range(0, log.n, step):
            sl = slice(i, i + step)
            n = len(log.t_utc_us[sl])
            writer.write(
                TimedSamples(
                    t_utc_us=log.t_utc_us[sl],
                    acc_g=log.acc_ms2[sl] / GRAVITY,
                    gyr_dps=np.full((n, 3), np.nan),  # acceleration-only log
                    session_break=i == 0,
                )
            )
    finally:
        writer.close()
    return log.n


def describe_span(log: AccLog) -> str:
    start = datetime.fromtimestamp(log.t_utc_us[0] / 1e6, UTC)
    end = datetime.fromtimestamp(log.t_utc_us[-1] / 1e6, UTC)
    hours = (end - start).total_seconds() / 3600
    return f"{start:%Y-%m-%d %H:%M:%S} → {end:%Y-%m-%d %H:%M:%S} UTC ({hours:.2f} h)"
