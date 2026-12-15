"""Learned step counter + activity context from an ONNX model exported by ``imu-fm export``.

Contract (read from the model card next to the ``.onnx``)::

    input   acc_g          (batch, 260, 3)  wrist accelerometer, g, 26 Hz, 10 s windows
    output  context_probs  (batch, classes) class names from ``outputs.context_probs``
            steps          (batch,)         expected number of steps in the window

The card must declare ``step_postprocessing: expected_capped``: window step counts are the
model's expected counts, clipped to a physical cadence ceiling and summed without gating.

The backend resamples the recording to the card's rate, cuts clock-aligned 10 s windows (the
same alignment as the native counter, so daily aggregation is unchanged), runs the model and
returns the :class:`~distrimuse_imu_mobility.backends.StepCounter` window frame plus one
probability column per context class.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.preprocessing.resample import GAP_FACTOR, resample_recording
from distrimuse_imu_mobility.schema import AXES, AccelRecording

#: A window counts as walking when the model says so or expects at least this many steps
#: (the same definition used to build the training labels).
MIN_WALK_STEPS = 5.0
#: Fast-running cadence; regressors can extrapolate wildly on out-of-distribution windows.
MAX_CADENCE_SPM = 210.0


class LearnedStepCounter:
    """:class:`~distrimuse_imu_mobility.backends.StepCounter` backed by an ONNX session."""

    def __init__(self, model_path: str | Path, batch: int = 128) -> None:
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - optional extra
            raise RuntimeError("the learned backend needs: uv sync --extra learned") from exc
        self.path = Path(model_path)
        if not self.path.is_file():
            raise FileNotFoundError(
                f"Missing learned model: {self.path}. Stage the registry-pinned artifact "
                "with scripts/sync_resources.py --weights, or supply an explicit model config."
            )
        card_path = self.path.with_suffix(".card.json")
        if not card_path.is_file():
            raise FileNotFoundError(
                f"Missing model card: {card_path}; weights require their versioned contract"
            )
        self.card = json.loads(card_path.read_text())
        self.model_sha256 = hashlib.sha256(self.path.read_bytes()).hexdigest()
        if not self.card.get("sha256"):
            raise ValueError("model card must declare the artifact sha256")
        if self.model_sha256 != self.card["sha256"]:
            raise ValueError("model checksum differs from its card")
        spec = self.card.get("input", {})
        if spec.get("units", "g") != "g":
            raise ValueError("learned model must accept acceleration in g")
        if self.card.get("step_postprocessing") != "expected_capped":
            raise ValueError("model card must declare step_postprocessing: expected_capped")
        self.name = "learned:" + self.card["name"]

        self.fs = float(spec.get("sample_rate_hz", 26.0))
        self.window_s = float(spec.get("window_s", 10.0))
        self.n = round(self.fs * self.window_s)
        self.classes = list(self.card.get("outputs", {}).get("context_probs", []))
        if "walking" not in self.classes or len(set(self.classes)) != len(self.classes):
            raise ValueError("model card must contain unique classes including walking")
        if (self.fs, self.window_s, self.n) != (26.0, 10.0, 260):
            raise ValueError("unsupported learned input contract")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(self.path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.batch = batch

    def __call__(self, rec: AccelRecording) -> pd.DataFrame:
        r = resample_recording(rec, self.fs)
        data = r.data[list(AXES)]
        if data.empty:
            return pd.DataFrame(columns=["walking", "steps", "cadence_spm"])
        key = data.index.floor(pd.Timedelta(seconds=self.window_s))
        starts, windows = [], []
        for start, chunk in data.groupby(key):
            if len(chunk) < 0.9 * self.n:
                continue
            arr = chunk.to_numpy(np.float32)[: self.n]
            if not np.isfinite(arr).all():
                continue
            gaps = chunk.index.to_series().diff().dt.total_seconds().dropna()
            if (gaps > GAP_FACTOR / self.fs).any():
                continue
            if len(arr) < self.n:  # pad a nearly complete window by edge repetition
                arr = np.pad(arr, ((0, self.n - len(arr)), (0, 0)), mode="edge")
            starts.append(start)
            windows.append(arr)
        if not windows:
            return pd.DataFrame(columns=["walking", "steps", "cadence_spm"])
        x = np.stack(windows)
        probs, steps = [], []
        for i in range(0, len(x), self.batch):
            p, s = self.session.run(None, {"acc_g": x[i : i + self.batch]})
            probs.append(p)
            steps.append(s.reshape(-1))
        steps_cap = MAX_CADENCE_SPM * self.window_s / 60.0  # physical ceiling per window
        probs_arr = np.concatenate(probs)
        if (
            probs_arr.shape != (len(x), len(self.classes))
            or not np.isfinite(probs_arr).all()
            or not np.isfinite(np.concatenate(steps)).all()
        ):
            raise ValueError("invalid learned model outputs")
        steps_arr = np.clip(np.concatenate(steps), 0, steps_cap)
        walk_idx = self.classes.index("walking")
        walking = (probs_arr.argmax(1) == walk_idx) | (steps_arr >= MIN_WALK_STEPS)
        out = pd.DataFrame(
            {
                "walking": walking,
                "steps": steps_arr,
                "cadence_spm": steps_arr * 60.0 / self.window_s,
            },
            index=pd.DatetimeIndex(starts, name="epoch"),
        )
        for k, c in enumerate(self.classes):
            out[f"p_{c}"] = probs_arr[:, k]
        return out
