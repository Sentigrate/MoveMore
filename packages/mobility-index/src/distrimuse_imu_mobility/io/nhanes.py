"""NHANES 2011–2014 raw wrist accelerometry (ActiGraph GT3X+, 80 Hz, calibrated, g).

Each participant is a ``<SEQN>.tar.bz2`` holding hourly ``*.sensor.csv`` files
(``HEADER_TIMESTAMP,X,Y,Z``) over ~7–9 days of free living. NHANES shifts dates to January 2000
but keeps the wall-clock time of day, which is what circadian and sleep metrics need.

The PAX summary files provide a weak, algorithm-derived reference per day and hour: wake-wear,
sleep-wear and non-wear minutes (``PAXWWMD/PAXSWMD/PAXNWMD``) and MIMS units. They are not ground
truth, but they are independent of our pipeline, which makes them useful for agreement checks.
"""

from __future__ import annotations

import shutil
import subprocess
import tarfile
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as pacsv

from distrimuse_imu_mobility.io.base import LabelledRecording, dataset_path
from distrimuse_imu_mobility.schema import AccelRecording

FS_NHANES = 80.0
# 2011–12 is cycle G, 2013–14 is cycle H.
CYCLES = {"raw80_g": ("2011", "G"), "raw80_h": ("2013", "H")}


def nhanes_archives() -> list[Path]:
    root = dataset_path("nhanes")
    return sorted(root.glob("raw80_*/*.tar.bz2"))


def _sensor_arrays(path: Path, max_hours: int | None) -> list[tuple[np.ndarray, np.ndarray]]:
    """Parse the hourly sensor CSVs of one archive, read as a *stream*.

    Random access into a bz2 tarball re-decompresses from the start for every member, which is
    quadratic in archive size. The ``bzip2`` command decompresses about twice as fast as Python's
    ``bz2`` module, so it is used when present; ``pyarrow`` parses the CSVs. Each hour is converted
    to numpy straight away, so only one hour exists twice in memory.
    """
    types = {
        "HEADER_TIMESTAMP": pa.timestamp("ns"),
        "X": pa.float32(),
        "Y": pa.float32(),
        "Z": pa.float32(),
    }
    opts = pacsv.ConvertOptions(column_types=types)
    tables: list[tuple[np.ndarray, np.ndarray]] = []
    bzip2 = shutil.which("bzip2")
    proc = subprocess.Popen([bzip2, "-dc", str(path)], stdout=subprocess.PIPE) if bzip2 else None
    try:
        with (
            tarfile.open(fileobj=proc.stdout, mode="r|")
            if proc is not None
            else tarfile.open(path, "r|bz2")
        ) as tar:
            for m in tar:
                if not m.name.endswith(".sensor.csv"):
                    continue
                fh = tar.extractfile(m)
                if fh is None:
                    continue
                tb = pacsv.read_csv(pa.py_buffer(fh.read()), convert_options=opts)
                xyz = np.column_stack([tb[ax].to_numpy() for ax in ("X", "Y", "Z")])
                tables.append((tb["HEADER_TIMESTAMP"].to_numpy(), xyz))
                del tb
                if max_hours is not None and len(tables) >= max_hours:
                    break
    finally:
        if proc is not None:
            if proc.stdout is not None:
                proc.stdout.close()
            if max_hours is not None:
                proc.kill()
            proc.wait()
    return tables


def read_nhanes_archive(path: Path, max_hours: int | None = None) -> pd.DataFrame:
    """Concatenate the hourly sensor CSVs of one participant (float32 to bound memory)."""
    parts = _sensor_arrays(Path(path), max_hours)
    if not parts:
        raise ValueError(f"{path}: no sensor CSVs")
    times = np.concatenate([t for t, _ in parts])
    xyz = np.concatenate([v for _, v in parts])
    del parts
    data = pd.DataFrame(xyz, index=pd.DatetimeIndex(times), columns=["x", "y", "z"], copy=False)
    del times, xyz
    if not data.index.is_monotonic_increasing:
        data = data.sort_index()
    if data.index.has_duplicates:
        data = data[~data.index.duplicated()]
    return data


def read_xpt(path: Path) -> pd.DataFrame:
    """A SAS transport file with byte strings decoded and stripped."""
    return decode_xpt(pd.read_sas(path))


def decode_xpt(frame: pd.DataFrame) -> pd.DataFrame:
    """Decode the byte-string columns of a ``pd.read_sas`` frame (in place) and zero its floats."""
    for col in frame.columns:
        if frame[col].dtype == object:
            frame[col] = frame[col].str.decode("utf-8").str.strip()
        elif frame[col].dtype.kind == "f":
            frame.loc[frame[col].abs() < 1e-50, col] = 0.0  # SAS transport stores 0 as ~5e-79
    return frame


def load_nhanes_recording(path: Path, max_hours: int | None = None) -> AccelRecording:
    """Read a participant archive with its original sample rate and provenance."""
    seqn = int(path.name.split(".")[0])
    year, cycle = CYCLES[path.parent.name]
    return AccelRecording(
        data=read_nhanes_archive(path, max_hours),
        fs=FS_NHANES,
        subject_id=f"nhanes-{seqn}",
        source="nhanes",
        meta={"seqn": seqn, "cycle": cycle, "year": year},
    )


def load_nhanes(
    max_participants: int | None = None, max_hours: int | None = None
) -> Iterator[LabelledRecording]:
    """Yield one multi-day recording per participant archive (no sample-level labels)."""
    for path in nhanes_archives()[:max_participants]:
        yield LabelledRecording(load_nhanes_recording(path, max_hours))


def pax_reference(seqn: int, cycle: str, year: str, level: str = "DAY") -> pd.DataFrame:
    """NHANES PAX day- or hour-level summary for one participant (``level`` = DAY or HR)."""
    root = dataset_path("nhanes", key="pax_summary")
    frame = pd.read_sas(root / year / f"PAX{level}_{cycle}.xpt")
    return decode_xpt(frame[frame["SEQN"] == seqn].copy()).reset_index(drop=True)


# --- Covariates, mortality and streaming download (external-validity study) -------------------

RAW_URL = "https://ftp.cdc.gov/pub/pax_{cycle}/{seqn}.tar.bz2"
YEAR_OF = {"G": "2011", "H": "2013"}
#: NCHS public-use Linked Mortality File (2019 release), fixed-width, 1-based columns.
MORTALITY_FILES = {
    "G": "NHANES_2011_2012_MORT_2019_PUBLIC.dat",
    "H": "NHANES_2013_2014_MORT_2019_PUBLIC.dat",
}


def parse_mortality(text: str) -> pd.DataFrame:
    """Parse the public LMF: SEQN 1–6, ELIGSTAT 15, MORTSTAT 16, UCOD_LEADING 17–19,
    PERMTH_INT 43–45, PERMTH_EXM 46–48 (NCHS read-in programs, 2019 release)."""

    def num(s: str) -> float:
        s = s.strip()
        return float(s) if s and s != "." else np.nan

    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        line = line.ljust(48)
        rows.append(
            {
                "SEQN": int(line[0:6]),
                "ELIGSTAT": num(line[14]),
                "MORTSTAT": num(line[15]),
                "UCOD_LEADING": line[16:19].strip() or None,
                "PERMTH_INT": num(line[42:45]),
                "PERMTH_EXM": num(line[45:48]),
            }
        )
    return pd.DataFrame(rows)


def load_covariates() -> pd.DataFrame:
    """One row per SEQN of cycles G and H: PAX status and NHANES valid days, demographics,
    BMI, physical functioning (PFQ) and linked mortality."""
    pax_root = dataset_path("nhanes", key="pax_summary")
    cov_root = dataset_path("nhanes", key="covariates")
    frames = []
    for cycle, year in YEAR_OF.items():
        demo = read_xpt(cov_root / year / f"DEMO_{cycle}.xpt")[["SEQN", "RIDAGEYR", "RIAGENDR"]]
        bmx = read_xpt(cov_root / year / f"BMX_{cycle}.xpt")[["SEQN", "BMXBMI"]]
        pfq = read_xpt(cov_root / year / f"PFQ_{cycle}.xpt")
        hd = read_xpt(pax_root / year / f"PAXHD_{cycle}.xpt")[["SEQN", "PAXSTS"]]
        day = read_xpt(pax_root / year / f"PAXDAY_{cycle}.xpt")
        pax_valid = (
            ((day["PAXWWMD"] + day["PAXSWMD"]) >= 960)
            .groupby(day["SEQN"])
            .sum()
            .rename("pax_valid_days")
        )
        mort = parse_mortality((cov_root / "mortality" / MORTALITY_FILES[cycle]).read_text())
        f = (
            demo.merge(hd, on="SEQN", how="left")
            .merge(pax_valid, left_on="SEQN", right_index=True, how="left")
            .merge(bmx, on="SEQN", how="left")
            .merge(pfq, on="SEQN", how="left")
            .merge(mort, on="SEQN", how="left")
        )
        f["cycle"] = cycle
        frames.append(f)
    out = pd.concat(frames, ignore_index=True)
    out["SEQN"] = out["SEQN"].astype(int)
    return out


#: Linked health measures for the NHANES extension: file prefix → columns (cycles G and H).
HEALTH_FILES = {
    "DEMO": ["WTMEC2YR"],
    "MGX": ["MGDCGSZ"],
    "CFQ": ["CFDDS", "CFDCST1", "CFDCST2", "CFDCST3", "CFDCSR", "CFDAST"],
    "DPQ": [f"DPQ0{i}0" for i in range(1, 10)],
    "HUQ": ["HUQ010", "HUQ071"],
    "MCQ": [
        "MCQ160A",
        "MCQ160B",
        "MCQ160C",
        "MCQ160E",
        "MCQ160F",
        "MCQ160G",
        "MCQ160K",
        "MCQ160O",
        "MCQ220",
    ],
    "DIQ": ["DIQ010"],
}


def load_health_measures() -> pd.DataFrame:
    """One row per SEQN of cycles G and H with the raw ``HEALTH_FILES`` columns (a column a
    cycle lacks, such as ``MCQ160O`` in 2011–12, is missing)."""
    cov_root = dataset_path("nhanes", key="covariates")
    frames = []
    for cycle, year in YEAR_OF.items():
        f = None
        for prefix, cols in HEALTH_FILES.items():
            raw = read_xpt(cov_root / year / f"{prefix}_{cycle}.xpt")
            part = raw[["SEQN", *[c for c in cols if c in raw.columns]]]
            f = part if f is None else f.merge(part, on="SEQN", how="outer")
        frames.append(f)
    out = pd.concat(frames, ignore_index=True)
    out["SEQN"] = out["SEQN"].astype(int)
    return out


def download_archive(seqn: int, cycle: str, dest_dir: Path, retries: int = 3) -> Path:
    """Download one raw archive to ``dest_dir`` with ``curl`` (atomic rename); returns its path.

    ``curl`` uses the system certificate store, which uv-managed Pythons lack.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"{seqn}.tar.bz2"
    if out.exists():
        return out
    part = out.with_suffix(".part")
    url = RAW_URL.format(cycle=cycle.lower(), seqn=seqn)
    cmd = ["curl", "-sSfL", "--retry", str(retries), "--max-time", "1800", "-o", str(part), url]
    subprocess.run(cmd, check=True)
    part.rename(out)
    return out
