"""Local NHANES sources that the research dashboard can open."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from distrimuse_imu_mobility.io.base import DatasetMissing
from distrimuse_imu_mobility.io.nhanes import CYCLES, load_nhanes_recording, nhanes_archives

from movemore.storage import Progress
from movemore.summaries import Workspace
from movemore.summary_utils import slugify

Source = Literal["raw", "study"]
DEFAULT_CACHE = Path(".local/nhanes/cache")


@dataclass(frozen=True)
class Participant:
    seqn: int
    source: Source
    path: Path
    cycle: str | None = None
    valid_days: int | None = None

    @property
    def name(self) -> str:
        if self.source == "raw":
            return f"Demo NHANES {self.seqn}"  # matches the existing demo workspace IDs
        return f"NHANES {self.seqn} (study)"

    @property
    def resident_id(self) -> str:
        return slugify(self.name)

    def ready(self, ws: Workspace) -> bool:
        folder = ws.resident_dir(self.resident_id)
        return (folder / "meta.json").is_file() and (folder / "index.parquet").is_file()

    def describe(self, ws: Workspace) -> dict[str, Any]:
        return {
            "seqn": self.seqn,
            "source": self.source,
            "cycle": self.cycle,
            "valid_days": self.valid_days,
            "resident": self.resident_id if self.ready(ws) else None,
        }

    def load(self, ws: Workspace, progress: Progress) -> str:
        # Publish only after the metrics and index are complete so a retry starts clean.
        with tempfile.TemporaryDirectory(prefix=".nhanes-", dir=ws.root) as staging:
            temporary = Workspace(Path(staging), ws.cfg)
            if self.source == "raw":
                progress(0.02, "Reading the 80 Hz NHANES archive")
                temporary.import_recording(
                    load_nhanes_recording(self.path),
                    self.name,
                    progress,
                    note="NHANES 2011-14 free-living demo",
                    resident_id=self.resident_id,
                )
            else:
                progress(0.1, "Reading the saved study metrics")
                record = json.loads(self.path.read_text())
                daily = pd.DataFrame(record["daily_native"]).set_index("date")
                learned = pd.DataFrame(record["daily_learned"]).set_index("date")
                daily = daily.drop(columns=learned.columns).join(learned)
                daily.index = pd.DatetimeIndex(daily.index, name="date")
                temporary.import_daily_only(
                    daily,
                    self.name,
                    "NHANES study daily metrics · Sentimo 8-bit edge step estimates",
                )
            temporary.resident_dir(self.resident_id).rename(ws.resident_dir(self.resident_id))
        progress(1.0, "Done")
        return self.resident_id


def raw_participants() -> dict[int, Participant]:
    try:
        archives = nhanes_archives()
    except DatasetMissing:
        return {}
    participants = {}
    for path in archives:
        seqn = path.name.removesuffix(".tar.bz2")
        cycle = CYCLES.get(path.parent.name)
        if seqn.isascii() and seqn.isdecimal() and cycle and path.is_file():
            participants[int(seqn)] = Participant(int(seqn), "raw", path, cycle=cycle[1])
    return participants


def study_participant(path: Path) -> Participant | None:
    if not path.stem.isascii() or not path.stem.isdecimal():
        return None
    try:
        entry = json.loads(path.read_text())
    except FileNotFoundError, ValueError:
        return None
    seqn = int(path.stem)
    if (
        not isinstance(entry, dict)
        or entry.get("SEQN") != seqn
        or not entry.get("daily_native")
        or not entry.get("daily_learned")
    ):
        return None
    return Participant(seqn, "study", path, valid_days=entry.get("n_valid_days"))
