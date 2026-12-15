"""imm-download <dataset>: fetch a public dataset into the data root ($MOBILITY_DATA_ROOT).

| dataset   | source                         | licence   | zipped  |
|-----------|--------------------------------|-----------|---------|
| capture24 | Oxford Research Archive        | CC BY 4.0 | 6.9 GB  |
| oxwalk    | Oxford Research Archive        | CC BY 4.0 | 290 MB  |
| pamap2    | UCI ML Repository              | CC BY 4.0 | ~650 MB |
| wisdm     | UCI ML Repository (WISDM 2019) | CC BY 4.0 | ~300 MB |
| bath      | Zenodo                         | CC BY 4.0 | 682 MB  |
| mobi_g    | Borealis                       | CC BY 4.0 | 65 MB   |
| gaitsav   | Zenodo                         | CC BY 4.0 | 14 MB   |
| strengthsense | Zenodo | EU/non-commercial research only | 592 MB |

Nested archives (UCI wraps an inner zip) are extracted recursively. Check free disk first.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

from distrimuse_imu_mobility.io.archive import extract_zip
from distrimuse_imu_mobility.io.base import data_root
from distrimuse_imu_mobility.io.public_movesense import download_public

SOURCES = {
    "capture24": (
        "https://ora.ox.ac.uk/objects/uuid:99d7c092-d865-4a19-b096-cc16440cd001/files/rpr76f381b",
        "",  # archive already contains capture24/
        15.0,
    ),
    "oxwalk": (
        "https://ora.ox.ac.uk/objects/uuid:19d3cb34-e2b3-4177-91b6-1bad0e0163e7/files/dcj82k7829",
        "oxwalk",
        2.5,
    ),
    "pamap2": (
        "https://archive.ics.uci.edu/static/public/231/pamap2+physical+activity+monitoring.zip",
        "pamap2",
        3.0,
    ),
    "wisdm": (
        "https://archive.ics.uci.edu/static/public/507/"
        "wisdm+smartphone+and+smartwatch+activity+and+biometrics+dataset.zip",
        "wisdm",
        2.0,
    ),
}


def _extract_recursive(archive: Path, target: Path) -> None:
    extract_zip(archive, target)
    for inner in list(target.rglob("*.zip")):
        _extract_recursive(inner, inner.parent)
        inner.unlink()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "dataset",
        choices=sorted([*SOURCES, "bath", "mobi_g", "gaitsav", "strengthsense"]),
        help="dataset to fetch (see the table above)",
    )
    args = parser.parse_args(argv)
    if args.dataset in {"bath", "mobi_g", "gaitsav", "strengthsense"}:
        print(download_public(args.dataset))
        return
    url, subdir, need_gb = SOURCES[args.dataset]
    target = data_root() / subdir
    target.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(target).free / 1e9
    if free_gb < need_gb:
        raise SystemExit(f"need ~{need_gb} GB free in {target}, have {free_gb:.1f} GB")
    archive = target / f"{args.dataset}-download.zip"
    subprocess.run(["curl", "-L", "--fail", "-o", str(archive), url], check=True)
    _extract_recursive(archive, target)
    archive.unlink()
    print(f"{args.dataset} ready under {target} (see datasets.yaml for the exact path)")


if __name__ == "__main__":
    main()
