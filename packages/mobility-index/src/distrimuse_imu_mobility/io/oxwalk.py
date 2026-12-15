"""OxWalk (Small et al., Oxford, CC BY 4.0): wrist step-count ground truth.

39 healthy adults, ~1 h of unscripted free living each, Axivity AX3 on the dominant wrist at
100 Hz (calibrated, g). Every step was annotated from foot-facing video as a single ``1`` at the
approximate heel strike. This is the dataset ``stepcount`` was fine-tuned on, so native-vs-stepcount
comparisons on it favour stepcount; it is still the best public wrist step reference.
"""

from __future__ import annotations

from collections.abc import Iterator

import pandas as pd

from distrimuse_imu_mobility.io.base import LabelledRecording, dataset_path
from distrimuse_imu_mobility.schema import AccelRecording


def load_oxwalk(rate: str = "100Hz") -> Iterator[LabelledRecording]:
    root = dataset_path("oxwalk") / f"Wrist_{rate}"
    fs = float(rate.removesuffix("Hz"))
    meta = pd.read_csv(dataset_path("oxwalk") / "metadata.csv").set_index("participant")
    for path in sorted(root.glob("P*_wrist*.csv")):
        pid = path.name.split("_")[0]
        raw = pd.read_csv(
            path,
            engine="pyarrow",
            dtype={"x": "float32", "y": "float32", "z": "float32", "annotation": "int8"},
        )
        index = pd.DatetimeIndex(pd.to_datetime(raw["timestamp"]))
        data = pd.DataFrame(raw[["x", "y", "z"]].to_numpy(), index=index, columns=["x", "y", "z"])
        keep = ~index.duplicated()
        rec = AccelRecording(
            data=data[keep],
            fs=fs,
            subject_id=f"oxwalk-{pid}",
            source="oxwalk",
            meta={"participant": pid, **meta.loc[pid].to_dict()} if pid in meta.index else {},
        )
        steps = index[(raw["annotation"].to_numpy() == 1)]
        yield LabelledRecording(rec, events={"steps": steps})
