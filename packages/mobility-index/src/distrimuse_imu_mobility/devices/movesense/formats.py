"""Load any supported wrist recording into an :class:`AccelRecording`.

Supported inputs (auto-detected):

* a recording folder written by ``imm-record`` / the dashboard (``session.json`` + parquet)
* a ``.zip`` of such a folder (what you upload from another machine)
* DistriMuSe collection CSV: ``timestamp`` (UTC epoch **µs**), ``acc_x..`` in **m/s²**
* DistriMuSe ``imu-samples-v1`` JSONL (one 8-sample batch per line, m/s²)
* generic CSV / parquet: ``time,x,y,z`` (local wall-clock time, g or m/s²)

Units are detected from the median vector magnitude (≈1 → g, ≈9.8 → m/s²), so a mislabeled file
cannot silently produce 9.8× ENMO.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.constants import GRAVITY
from distrimuse_imu_mobility.devices.movesense.clock import host_timezone
from distrimuse_imu_mobility.devices.movesense.recording import (
    is_recording_folder,
    read_recording,
)
from distrimuse_imu_mobility.io.archive import extract_zip
from distrimuse_imu_mobility.io.base import first_pass
from distrimuse_imu_mobility.schema import AXES, AccelRecording


class UnsupportedFormat(ValueError):
    """The file is not a recording format :func:`load_any` reads."""


def to_g(values: np.ndarray) -> np.ndarray:
    """Divide by g when the data is evidently in m/s²."""
    med = float(np.median(np.linalg.norm(values, axis=1)))
    return values / GRAVITY if med > 4.0 else values


def _estimate_fs(index: pd.DatetimeIndex) -> float:
    dt = np.diff(index.as_unit("ns").asi8[:20_000]) / 1e9
    dt = dt[dt > 0]
    return float(round(1.0 / np.median(dt), 2)) if len(dt) else 50.0


def _frame_to_recording(
    index: pd.DatetimeIndex,
    values: np.ndarray,
    subject: str,
    source: str,
    fs: float | None = None,
    *,
    utc_order: bool = False,
) -> AccelRecording:
    """``utc_order``: ``index`` is local time converted from UTC, already in UTC order."""
    data = pd.DataFrame(to_g(values.astype(float)), index=index, columns=list(AXES))
    if not utc_order:
        data = data.sort_index(kind="stable")
    data = data[first_pass(data.index)]
    return AccelRecording(data, fs or _estimate_fs(data.index), subject, source)


def _utc_us_to_local(us: np.ndarray, tz: str) -> tuple[pd.DatetimeIndex, np.ndarray]:
    """Local wall-clock times in UTC order, and the order that sorts ``us``."""
    us = np.asarray(us, dtype=np.int64)
    order = np.argsort(us, kind="stable")
    idx = pd.to_datetime(us[order], unit="us", utc=True)
    return idx.tz_convert(tz).tz_localize(None), order


def load_any(
    path: str | Path, subject: str | None = None, timezone: str | None = None
) -> AccelRecording:
    """Detect the format of ``path`` and load it (local wall-clock time, acceleration in g)."""
    p = Path(path)
    subj = subject or p.stem
    tz = timezone or host_timezone()
    if is_recording_folder(p):
        return read_recording(p, subj)
    if p.suffix == ".zip":
        with tempfile.TemporaryDirectory() as tmp:
            extract_zip(p, Path(tmp))
            found = [d for d in Path(tmp).rglob("session.json")]
            if found:
                return read_recording(found[0].parent, subj)
            files = [f for f in Path(tmp).rglob("*") if f.suffix in {".csv", ".gz", ".jsonl"}]
            if len(files) == 1:
                return load_any(files[0], subj, tz)
            raise UnsupportedFormat("zip must contain a recording folder or exactly one data file")
    if p.suffix == ".jsonl":
        return _load_imu_samples_jsonl(p, subj, tz)
    if p.suffix == ".parquet":
        frame = pd.read_parquet(p)
    elif p.name.endswith((".csv", ".csv.gz", ".txt")):
        frame = pd.read_csv(p, engine="pyarrow")
    else:
        raise UnsupportedFormat(f"unsupported file type: {p.name}")
    cols = {c.lower(): c for c in frame.columns}
    if {"timestamp", "acc_x", "acc_y", "acc_z"} <= set(cols):  # DistriMuSe collection CSV
        idx, order = _utc_us_to_local(frame[cols["timestamp"]].to_numpy(), tz)
        vals = frame[[cols["acc_x"], cols["acc_y"], cols["acc_z"]]].to_numpy()[order]
        return _frame_to_recording(idx, vals, subj, "distrimuse_collection_csv", utc_order=True)
    time_col = "time" if "time" in cols else "timestamp" if "timestamp" in cols else None
    if time_col and {"x", "y", "z"} <= set(cols):  # generic contract (OxWalk/Capture-24 style too)
        t = frame[cols[time_col]]
        idx = pd.DatetimeIndex(
            pd.to_datetime(t)
            if not pd.api.types.is_numeric_dtype(t)
            else pd.to_datetime(t, unit="s")
        )
        vals = frame[[cols["x"], cols["y"], cols["z"]]].to_numpy()
        aware = idx.tz is not None
        if aware:
            order = np.argsort(idx.asi8, kind="stable")
            idx, vals = idx[order].tz_convert(tz).tz_localize(None), vals[order]
        return _frame_to_recording(idx, vals, subj, "csv", utc_order=aware)
    raise UnsupportedFormat(
        f"cannot recognise columns {list(frame.columns)[:8]}; expected time,x,y,z or "
        "timestamp,acc_x,acc_y,acc_z"
    )


def _load_imu_samples_jsonl(p: Path, subj: str, tz: str) -> AccelRecording:
    times, rows, fs = [], [], 104.0
    with p.open() as fh:
        for line in fh:
            if not line.strip():
                continue
            rec = json.loads(line)
            fs = float(rec.get("sample_rate_hz", fs))
            t0 = pd.Timestamp(rec["timestamp"]).value // 1000  # µs
            samples = np.asarray(rec["samples"], dtype=float)
            times.append(t0 + np.round(np.arange(len(samples)) * 1e6 / fs).astype(np.int64))
            rows.append(samples[:, :3])
    if not rows:
        raise UnsupportedFormat("empty JSONL")
    idx, order = _utc_us_to_local(np.concatenate(times), tz)
    return _frame_to_recording(
        idx, np.vstack(rows)[order], subj, "imu_samples_v1", fs, utc_order=True
    )
