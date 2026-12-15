"""Verified downloads for the public Movesense research benchmarks.

Raw files remain under the ignored data root; provider records and checksums are retained.
Bath's Original archive is sufficient: Normalised contains a redundant transformed copy.
StrengthSense has conflicting terms: its description limits use to EU/non-commercial research.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.request
from pathlib import Path

from distrimuse_imu_mobility.io.archive import extract_zip
from distrimuse_imu_mobility.io.base import data_root

RECORDS = {"bath": "4390498", "gaitsav": "7756444", "strengthsense": "17424677"}
BOREALIS = "https://borealisdata.ca/api/datasets/:persistentId/?persistentId=doi:10.5683/SP4/BL2YTA"


def _json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=120) as response:
        return json.load(response)


def md5_file(path: Path) -> str:
    digest = hashlib.md5()  # Provider integrity checks, not a security primitive.
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_public(name: str) -> Path:
    target = data_root() / "movesense_public" / name
    target.mkdir(parents=True, exist_ok=True)
    if name == "mobi_g":
        record = _json(BOREALIS)
        files = [
            (
                f["dataFile"].get("originalFileName", f["dataFile"]["filename"]),
                f"https://borealisdata.ca/api/access/datafile/{f['dataFile']['id']}?format=original",
                f["dataFile"]["md5"],
                f["dataFile"]["filesize"],
            )
            for f in record["data"]["latestVersion"]["files"]
            if not f["restricted"]
        ]
    else:
        record = _json(f"https://zenodo.org/api/records/{RECORDS[name]}")
        files = [
            (f["key"], f["links"]["self"], f["checksum"].removeprefix("md5:"), f["size"])
            for f in record["files"]
            if not (name == "bath" and f["key"] == "Normalised.zip")
        ]
    (target / "record.json").write_text(json.dumps(record, indent=2) + "\n")
    manifest = []
    for filename, url, checksum, size in files:
        path = target / filename
        # Reuse the original locally cached StrengthSense CSVs without duplicating ~2 GB.
        if (
            name == "strengthsense"
            and filename.endswith(".zip")
            and (target / "extracted" / "final IMU dataset").exists()
        ):
            manifest.append(
                {
                    "file": filename,
                    "status": "existing_extracted_cache",
                    "archive_verified": False,
                    "expected_md5": checksum,
                }
            )
            continue
        if not path.exists() or md5_file(path) != checksum:
            if shutil.disk_usage(target).free < size * 4:
                raise OSError(f"insufficient extraction space for {filename}")
            part = path.with_name(path.name + ".part")
            with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as out:
                shutil.copyfileobj(response, out)
            if md5_file(part) != checksum:
                raise ValueError(f"checksum mismatch: {part}")
            part.replace(path)
        if path.suffix == ".zip":
            extract_zip(path, target / "extracted")
        manifest.append(
            {
                "file": filename,
                "url": url,
                "bytes": path.stat().st_size,
                "md5": checksum,
                "status": "verified",
            }
        )
        print(f"Verified {name}/{filename}", flush=True)
    (target / "download_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return target
