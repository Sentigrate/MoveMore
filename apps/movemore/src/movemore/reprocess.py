"""Explicitly append a measurement revision from an original recording."""

from __future__ import annotations

import argparse
from pathlib import Path

from distrimuse_imu_mobility.devices.movesense.formats import load_any

from movemore.settings import app_config
from movemore.summaries import Workspace


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True, help="workspace directory")
    parser.add_argument("--resident", required=True, help="resident id (folder name)")
    parser.add_argument(
        "--upload-id",
        required=True,
        help="upload to recompute; it is kept and a revision is appended",
    )
    parser.add_argument("--recording", type=Path, required=True, help="recording to recompute")
    parser.add_argument(
        "--config", type=Path, help="metrics YAML (default: the bundled MoveMore config)"
    )
    args = parser.parse_args(argv)
    rec = load_any(args.recording, subject=args.resident)
    ws = Workspace(args.workspace, app_config(args.config))
    print(ws.reprocess_recording(rec, args.resident, args.upload_id))


if __name__ == "__main__":
    main()
