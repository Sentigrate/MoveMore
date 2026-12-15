"""imm-compute: daily metrics (0–7) for every recording of a dataset, or for one recording.

    imm-compute nhanes --out outputs/nhanes_daily.parquet
    imm-compute file recordings/week1 --subject p01 --out outputs/week1_daily.parquet

"file" reads an imm-record or imm-logger folder or zip, a DistriMuSe collection CSV,
imu-samples JSONL, or a time,x,y,z CSV/parquet (g or m/s², detected automatically).
"v35" is an internal dataset that is not distributed.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

from distrimuse_imu_mobility.config import load_config
from distrimuse_imu_mobility.io.base import LabelledRecording
from distrimuse_imu_mobility.pipeline import compute_recording

log = logging.getLogger("imm-compute")


def _from_file(path: str, subject: str) -> Iterator[LabelledRecording]:
    from distrimuse_imu_mobility.devices.movesense.formats import load_any

    yield LabelledRecording(load_any(path, subject=subject))


def _recordings(args: argparse.Namespace) -> Iterator[LabelledRecording]:
    if args.source == "file":
        yield from _from_file(args.path, args.subject)
    elif args.source == "nhanes":
        from distrimuse_imu_mobility.io.nhanes import load_nhanes

        yield from load_nhanes(args.limit)
    elif args.source == "capture24":
        from distrimuse_imu_mobility.io.capture24 import capture24_participants, load_capture24

        yield from load_capture24(capture24_participants()[: args.limit])
    elif args.source == "v35":
        from distrimuse_imu_mobility.io.internal_v35 import load_v35

        yield from load_v35()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "source",
        choices=["file", "nhanes", "capture24", "v35"],
        help="one recording (file) or a dataset in the data root (v35: internal)",
    )
    parser.add_argument("path", nargs="?", help="file or recording folder (source=file)")
    parser.add_argument("--subject", default="resident", help="subject id for source=file")
    parser.add_argument("--config", default=None, help="metrics YAML (default: the engine config)")
    parser.add_argument(
        "--limit", type=int, default=None, help="at most this many participants (nhanes, capture24)"
    )
    parser.add_argument(
        "--assume-worn",
        action="store_true",
        help="skip non-wear detection (supervised lab sessions; always on for v35)",
    )
    parser.add_argument("--out", required=True, type=Path, help="output parquet")
    args = parser.parse_args(argv)
    if args.source == "file" and not args.path:
        parser.error("source 'file' needs a path")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    cfg = load_config(args.config)
    tables = []
    for lr in _recordings(args):
        log.info("computing %s (%.1f h)", lr.rec.subject_id, lr.rec.duration_s / 3600)
        res = compute_recording(lr.rec, cfg, assume_worn=args.assume_worn or args.source == "v35")
        tables.append(res.daily)
    if not tables:
        raise SystemExit(f"no recordings found for {args.source}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(tables).to_parquet(args.out)
    log.info("wrote %s", args.out)


if __name__ == "__main__":
    main()
