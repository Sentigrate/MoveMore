"""DistriMuSe internal v35 dataset: scripted ~10 min lab sessions, Movesense wrist, 104 Hz, m/s².

Each (person, scenario) session becomes one :class:`LabelledRecording` with acceleration converted
to g (÷ ``constants.GRAVITY``) and UTC timestamps converted to Brussels local time.
Labels keep the core taxonomy: ``big_movement`` (WALK, TURN, …), ``state`` and ``hand_activity``
(−1 = unlabelled). These sessions validate *window-level* detectors only; they are far too short
for any daily, circadian or sleep metric.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import pandas as pd

from distrimuse_imu_mobility.constants import GRAVITY
from distrimuse_imu_mobility.constants import MOVESENSE_FS as FS
from distrimuse_imu_mobility.io.base import (
    LabelledRecording,
    dataset_entry,
    dataset_path,
    first_pass,
    to_local_naive,
)
from distrimuse_imu_mobility.schema import AccelRecording

ACC_COLUMNS = ["acc_x", "acc_y", "acc_z"]
LABEL_COLUMNS = ["big_movement", "state", "hand_activity"]


def load_v35(
    splits: Sequence[str] = ("train", "val", "test"),
    persons: Sequence[int] | None = None,
) -> Iterator[LabelledRecording]:
    """Yield one labelled recording per (split, person, scenario) session."""
    root = dataset_path("internal_v35")
    tz = dataset_entry("internal_v35").get("timezone", "Europe/Brussels")
    for split in splits:
        cols = ["timestamp_dt", "person_id", "scenario_id", *ACC_COLUMNS, *LABEL_COLUMNS]
        frame = pd.read_parquet(root / f"{split}.parquet", columns=cols)
        if persons is not None:
            frame = frame[frame["person_id"].isin(persons)]
        for (person, scenario), s in frame.groupby(["person_id", "scenario_id"], sort=True):
            s = s.sort_values("timestamp_dt")
            index = to_local_naive(s["timestamp_dt"], tz)
            data = pd.DataFrame(
                (s[ACC_COLUMNS] / GRAVITY).to_numpy(), index=index, columns=["x", "y", "z"]
            )
            keep = first_pass(index)
            data = data[keep]
            rec = AccelRecording(
                data=data,
                fs=float(FS),
                subject_id=f"v35-p{int(person):02d}",
                source="internal_v35",
                meta={"split": split, "person_id": int(person), "scenario_id": int(scenario)},
            )
            labels = pd.DataFrame(s[LABEL_COLUMNS].to_numpy(), index=index, columns=LABEL_COLUMNS)
            yield LabelledRecording(rec, labels[keep])
