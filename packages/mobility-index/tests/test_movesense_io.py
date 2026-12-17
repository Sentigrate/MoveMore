"""Movesense clock, recording folders and load_any formats."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from distrimuse_imu_mobility.constants import GRAVITY
from distrimuse_imu_mobility.devices.movesense.clock import SensorClock, TimedSamples
from distrimuse_imu_mobility.devices.movesense.formats import load_any
from distrimuse_imu_mobility.devices.movesense.gsp import DetailedTime
from distrimuse_imu_mobility.devices.movesense.recording import (
    RecordingWriter,
    read_recording,
    read_recording_frame,
)

FIX = Path(__file__).parent / "fixtures"
T_UTC_US = int(pd.Timestamp("2026-10-04 08:59:30", tz="UTC").value // 1000)


def _samples(start_us: int, n: int, fs: float = 104.0, brk: bool = False) -> TimedSamples:
    t = start_us + np.round(np.arange(n) * 1e6 / fs).astype(np.int64)
    acc = np.tile([0.0, 0.0, 1.0], (n, 1))
    return TimedSamples(t, acc, np.zeros((n, 3)), brk)


def test_clock_detailed_anchor_and_breaks() -> None:
    clock = SensorClock(104.0)
    clock.anchor_detailed(
        DetailedTime(utc_us=1_000_000_000, relative_ms=500, tick_rate=0, accuracy=0)
    )
    t, brk = clock.stamp(t0_ms=1000, n=8)
    assert t[0] == 1_000_000_000 + 500_000 and not brk
    _, brk = clock.stamp(t0_ms=1000 + round(8 * 1000 / 104), n=8)
    assert not brk
    _, brk = clock.stamp(t0_ms=5000, n=8)  # 4 s jump → break
    assert brk and clock.breaks == 1


def test_writer_rotates_hours_and_reads_back_in_local_time(tmp_path: Path) -> None:
    w = RecordingWriter(tmp_path / "rec", "Movesense 000098", 104.0, flush_every_s=10)
    for k in range(9):  # 9 × 10 s across the 09:00 UTC hour boundary
        w.write(_samples(T_UTC_US + k * 10_000_000, 1040))
    w.write(_samples(T_UTC_US + 200_000_000, 104, brk=True))  # a gap
    w.close()
    hours = sorted(p.name for p in (tmp_path / "rec").glob("samples-*.parquet"))
    assert hours == ["samples-20261004T08.parquet", "samples-20261004T09.parquet"]
    assert not list((tmp_path / "rec" / "parts").glob("*.parquet"))
    frame, info = read_recording_frame(tmp_path / "rec")
    assert len(frame) == 9 * 1040 + 104 and info.samples == len(frame)
    assert len(info.gaps) == 1
    meta = json.loads((tmp_path / "rec" / "session.json").read_text())
    meta["timezone"] = "Europe/Brussels"
    (tmp_path / "rec" / "session.json").write_text(json.dumps(meta))
    rec = read_recording(tmp_path / "rec")
    assert rec.data.index[0] == pd.Timestamp("2026-10-04 10:59:30")  # CEST = UTC+2
    assert rec.data["z"].median() == pytest.approx(1.0)


def test_writer_survives_crash_and_resumes(tmp_path: Path) -> None:
    w = RecordingWriter(tmp_path / "rec", "dev", 104.0, flush_every_s=5)
    w.write(_samples(T_UTC_US, 1040))  # flushed to parts/, never closed ("crash")
    frame, _ = read_recording_frame(tmp_path / "rec")
    assert len(frame) == 1040
    w2 = RecordingWriter(tmp_path / "rec", "dev", 104.0)  # restart compacts leftovers
    w2.write(_samples(T_UTC_US + 3_600_000_000, 104))
    w2.close()
    frame, info = read_recording_frame(tmp_path / "rec")
    assert len(frame) == 1040 + 104 and info.samples == 1040 + 104


def test_load_any_collection_csv_converts_units_and_time(tmp_path: Path) -> None:
    # Same columns/units as the DistriMuSe collection CSV fixture, but a still wrist.
    header = pd.read_csv(FIX / "movesense_imu9_expected.csv", nrows=0).columns
    n = 1040
    t_us = T_UTC_US + np.round(np.arange(n) * 1e6 / 104).astype(np.int64)
    raw = pd.DataFrame(0.0, index=range(n), columns=header)
    raw["timestamp"] = t_us.astype(float)
    raw["acc_z"] = 9.81
    raw.to_csv(tmp_path / "240530000098.csv", index=False)
    rec = load_any(tmp_path / "240530000098.csv", timezone="Europe/Brussels")
    assert rec.data["z"].iloc[0] == pytest.approx(1.0)
    assert rec.data.index[0] == pd.Timestamp("2026-10-04 10:59:30")
    assert rec.fs == pytest.approx(104.0, rel=0.01)


def test_load_any_zip_of_recording_and_generic_csv(tmp_path: Path) -> None:
    w = RecordingWriter(tmp_path / "rec", "dev", 104.0)
    w.write(_samples(T_UTC_US, 2080))
    w.close()
    z = tmp_path / "rec.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for f in (tmp_path / "rec").rglob("*"):
            zf.write(f, f.relative_to(tmp_path))
    assert len(load_any(z).data) == 2080
    idx = pd.date_range("2026-10-04 10:00", periods=500, freq="20ms")
    pd.DataFrame(
        {"time": idx.strftime("%Y-%m-%d %H:%M:%S.%f"), "x": 0.0, "y": 0.0, "z": 9.81}
    ).to_csv(tmp_path / "g.csv", index=False)
    rec = load_any(tmp_path / "g.csv")
    assert rec.fs == pytest.approx(50.0) and rec.data["z"].iloc[0] == pytest.approx(1.0)
    rec = load_any(tmp_path / "g.csv")
    assert len(rec.data) == 500 and rec.fs == pytest.approx(50.0)
    assert rec.data["z"].iloc[0] == pytest.approx(9.81 / GRAVITY)  # m/s² detected and converted


def test_load_any_imu_samples_jsonl(tmp_path: Path) -> None:
    lines = []
    for k in range(20):  # 8-sample batches at 104 Hz, m/s²
        t = pd.Timestamp("2026-10-04 08:59:30", tz="UTC") + pd.Timedelta(seconds=k * 8 / 104)
        lines.append(
            json.dumps(
                {
                    "timestamp": t.isoformat(),
                    "sample_rate_hz": 104,
                    "samples": [[0.0, 0.0, 9.81, 0.1, 0.2, 0.3]] * 8,
                }
            )
        )
    path = tmp_path / "imu.jsonl"
    path.write_text("\n".join(lines) + "\n\n")
    rec = load_any(path, timezone="Europe/Brussels")
    assert len(rec.data) == 160 and rec.fs == 104.0 and rec.source == "imu_samples_v1"
    assert rec.data.index[0] == pd.Timestamp("2026-10-04 10:59:30")
    assert rec.data["z"].to_numpy() == pytest.approx(1.0)  # only the first three columns, in g
    assert (np.diff(rec.data.index.asi8) > 0).all()


def test_remove_range_drops_samples_and_inner_gaps(tmp_path: Path) -> None:
    w = RecordingWriter(tmp_path / "rec", "dev", 104.0)
    w.write(_samples(T_UTC_US, 1040))
    w.write(_samples(T_UTC_US + 30_000_000, 1040, brk=True))  # 20 s gap, then 10 s more
    w.flush()
    assert len(w.info.gaps) == 1
    t0_ns = (T_UTC_US + 5_000_000) * 1000
    t1_ns = (T_UTC_US + 40_000_000) * 1000
    removed = w.remove_range(t0_ns, t1_ns)
    w.close()
    frame, info = read_recording_frame(tmp_path / "rec")
    t = frame["time_utc_ns"].to_numpy()
    assert removed == 2080 - len(frame) and not ((t >= t0_ns) & (t <= t1_ns)).any()
    assert info.samples == len(frame) and info.gaps == []  # the gap lay inside the span


def _autumn_dst_utc_us(fs: float, seed: int = 0) -> np.ndarray:
    """Two hours of jittered timestamps around the 2026-10-25 01:00 UTC clock change in Brussels."""
    start = int(pd.Timestamp("2026-10-25 00:30", tz="UTC").value // 1000)
    n = int(2 * 3600 * fs)
    jitter = np.random.default_rng(seed).integers(-200, 200, n)
    return start + np.round(np.arange(n) * 1e6 / fs).astype(np.int64) + jitter


def test_recording_keeps_first_pass_of_repeated_autumn_hour(tmp_path: Path) -> None:
    fs = 104.0
    t = _autumn_dst_utc_us(fs)
    w = RecordingWriter(tmp_path / "rec", "dev", fs, flush_every_s=3600)
    w.write(TimedSamples(t, np.tile([0.0, 0.0, 1.0], (len(t), 1)), np.zeros((len(t), 3)), False))
    w.close()
    meta = json.loads((tmp_path / "rec" / "session.json").read_text())
    meta["timezone"] = "Europe/Brussels"
    (tmp_path / "rec" / "session.json").write_text(json.dumps(meta))
    idx = read_recording(tmp_path / "rec").data.index
    assert idx.is_monotonic_increasing and not idx.has_duplicates
    assert idx[0].floor("s") == pd.Timestamp("2026-10-25 02:30")
    assert idx[-1].floor("s") == pd.Timestamp("2026-10-25 03:29:59")
    # 02:30–03:00 CEST kept; the repeated 02:00–03:00 CET dropped; 03:00–03:30 CET kept
    assert len(idx) == pytest.approx(3600 * fs, abs=2)


def test_generic_csv_with_utc_offsets_crosses_autumn_change(tmp_path: Path) -> None:
    fs = 25.0
    t = _autumn_dst_utc_us(fs, seed=1)
    order = np.random.default_rng(2).permutation(len(t))  # rows out of order in the file
    times = pd.to_datetime(t[order], unit="us", utc=True)
    frame = pd.DataFrame({"time": times.strftime("%Y-%m-%dT%H:%M:%S.%f%z"), "x": 0.0, "y": 0.0})
    frame["z"] = 1.0
    frame.to_csv(tmp_path / "rec.csv", index=False)
    idx = load_any(tmp_path / "rec.csv", timezone="Europe/Brussels").data.index
    assert idx.is_monotonic_increasing and not idx.has_duplicates
    assert len(idx) == pytest.approx(3600 * fs, abs=2)
