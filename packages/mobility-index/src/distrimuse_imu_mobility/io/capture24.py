"""Capture-24 (Chan Chang et al., Oxford, CC BY 4.0): ~24 h free-living wrist data with labels.

151 adults, Axivity AX3 on the dominant wrist at 100 Hz (g), each ~24 h. Annotations come from a
wearable camera (daytime) and a sleep diary (night), as free-text compendium codes mapped to label
schemes in ``annotation-label-dictionary.csv``. We use:

* ``label:Walmsley2020`` — sleep / sedentary / light / moderate-vigorous (intensity bands, sleep)
* ``label:WillettsSpecific2018`` — includes ``walking`` (walking gate, bouts) and ``sleep``

The sleep label is diary-based, i.e. closer to *time in bed* than to PSG sleep — exactly the
distinction between sleep window and time in bed (metric 6).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import pandas as pd

from distrimuse_imu_mobility.io.base import LabelledRecording, dataset_path
from distrimuse_imu_mobility.schema import AccelRecording

LABEL_SCHEMES = ("label:Walmsley2020", "label:WillettsSpecific2018")


def capture24_participants() -> list[str]:
    return sorted(p.name.split(".")[0] for p in dataset_path("capture24").glob("P*.csv.gz"))


def annotation_dictionary() -> pd.DataFrame:
    return pd.read_csv(
        dataset_path("capture24") / "annotation-label-dictionary.csv",
        index_col="annotation",
        dtype="string",
    )


def load_capture24(participants: Sequence[str] | None = None) -> Iterator[LabelledRecording]:
    root = dataset_path("capture24")
    labels_map = annotation_dictionary()
    for pid in participants or capture24_participants():
        raw = pd.read_csv(
            root / f"{pid}.csv.gz",
            engine="pyarrow",  # ~15× faster than the C engine on these 8M-row files
            dtype={"x": "float32", "y": "float32", "z": "float32", "annotation": "string"},
        )
        index = pd.DatetimeIndex(raw.pop("time"))
        keep = ~index.duplicated()
        data = pd.DataFrame(raw[["x", "y", "z"]].to_numpy(), index=index, columns=["x", "y", "z"])[
            keep
        ]
        ann = raw["annotation"]
        labels = pd.DataFrame(
            {s.split(":")[1].lower(): ann.map(labels_map[s]).to_numpy() for s in LABEL_SCHEMES},
            index=index,
        )[keep]
        rec = AccelRecording(data, 100.0, f"capture24-{pid}", "capture24", {"participant": pid})
        yield LabelledRecording(rec, labels)
