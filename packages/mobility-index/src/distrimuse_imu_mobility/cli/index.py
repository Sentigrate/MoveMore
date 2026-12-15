"""imm-index: composite mobility index from a daily metrics parquet (imm-compute output).

imm-index outputs/nhanes_daily.parquet --out outputs/nhanes_index.parquet --explain
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from distrimuse_imu_mobility.config import load_config
from distrimuse_imu_mobility.index.composite import explain
from distrimuse_imu_mobility.pipeline import compute_index


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("daily", type=Path, help="daily metrics parquet from imm-compute")
    parser.add_argument("--out", required=True, type=Path, help="output parquet")
    parser.add_argument("--config", default=None, help="metrics YAML (default: the engine config)")
    parser.add_argument("--explain", action="store_true", help="print the nurse-facing one-liner")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    index = compute_index(pd.read_parquet(args.daily), cfg)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    index.to_parquet(args.out)
    if args.explain:
        for date, row in index.iterrows():
            print(f"{row['subject_id']}  {pd.Timestamp(date).date()}  {explain(row)}")


if __name__ == "__main__":
    main()
