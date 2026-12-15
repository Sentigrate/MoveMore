"""Learned step counter post-processing, with a mocked ONNX session and the committed card."""

from __future__ import annotations

import hashlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from distrimuse_imu_mobility.backends.learned.onnx_backend import LearnedStepCounter
from distrimuse_imu_mobility.testing import make_recording, still

CARD = Path(__file__).resolve().parents[3] / "models/sentimo_edge_s_int8.card.json"


@pytest.fixture
def fake_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Mock]:
    """Fake weights with a matching copy of the committed card; the session is a mock."""
    model = tmp_path / "model.onnx"
    model.write_bytes(b"weights")
    card = json.loads(CARD.read_text())
    card["sha256"] = hashlib.sha256(b"weights").hexdigest()
    model.with_suffix(".card.json").write_text(json.dumps(card))
    session = Mock()
    ort = types.SimpleNamespace(
        SessionOptions=types.SimpleNamespace, InferenceSession=Mock(return_value=session)
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    return model, session


def _outputs(probs: list[list[float]], steps: list[float]) -> list[np.ndarray]:
    return [np.array(probs, dtype=np.float32), np.array(steps, dtype=np.float32)]


def test_expected_counts_are_capped_not_gated(fake_model: tuple[Path, Mock]) -> None:
    model, session = fake_model
    counter = LearnedStepCounter(model)
    assert counter.name == "learned:sentimo_edge_s_int8"
    session.run.return_value = _outputs([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.25, 8.75, 99])
    out = counter(make_recording(still(26 * 30, np.random.default_rng(0)), 26))
    # Non-walking rates are kept as expected counts; 99 is capped at 210 spm × 10 s = 35.
    assert out.steps.tolist() == [0.25, 8.75, 35]
    assert out.walking.tolist() == [False, True, True]
    assert np.allclose(out.cadence_spm, out.steps * 6)
    assert list(out.filter(like="p_")) == ["p_rest", "p_walking", "p_other_active"]


def test_windows_with_gaps_are_skipped(fake_model: tuple[Path, Mock]) -> None:
    model, session = fake_model
    counter = LearnedStepCounter(model)
    rec = make_recording(still(26 * 30, np.random.default_rng(0)), 26)
    rec = rec.with_data(rec.data.drop(rec.data.index[300:320]))  # 0.8 s hole in window 2
    session.run.return_value = _outputs([[1, 0, 0], [1, 0, 0]], [0.0, 0.0])
    out = counter(rec)
    assert len(out) == 2
    assert session.run.call_args.args[1]["acc_g"].shape == (2, 260, 3)
    assert (out.index.second == np.array([0, 20])).all()


def test_card_must_declare_expected_counts(fake_model: tuple[Path, Mock]) -> None:
    model, _ = fake_model
    card_path = model.with_suffix(".card.json")
    card = json.loads(card_path.read_text())
    del card["step_postprocessing"]
    card_path.write_text(json.dumps(card))
    with pytest.raises(ValueError, match="expected_capped"):
        LearnedStepCounter(model)


def test_nonfinite_outputs_are_rejected(fake_model: tuple[Path, Mock]) -> None:
    model, session = fake_model
    counter = LearnedStepCounter(model)
    session.run.return_value = _outputs([[1, 0, 0]] * 3, [0.0, np.nan, 0.0])
    with pytest.raises(ValueError, match="invalid learned model outputs"):
        counter(make_recording(still(26 * 30, np.random.default_rng(0)), 26))
