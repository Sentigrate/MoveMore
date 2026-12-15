"""The staged three-class model runs through the engine's learned backend."""

import numpy as np
import pytest
from distrimuse_imu_mobility.backends.learned.onnx_backend import LearnedStepCounter
from distrimuse_imu_mobility.testing import make_recording, still

from movemore.settings import RESOURCE_ROOT

MODEL = RESOURCE_ROOT / "models/sentimo_edge_s_int8.onnx"


@pytest.mark.skipif(not MODEL.exists(), reason="export not installed")
def test_threeclass_export_contract():
    pytest.importorskip("onnxruntime")
    counter = LearnedStepCounter(MODEL)
    rec = make_recording(still(26 * 30, np.random.default_rng(0)), 26)
    out = counter(rec)
    assert len(out) == 3
    assert list(out.filter(like="p_")) == ["p_rest", "p_walking", "p_other_active"]
    assert np.allclose(out.filter(like="p_").sum(axis=1), 1, atol=0.01)
    assert out.steps.between(0, 35).all()
    assert counter.name == "learned:sentimo_edge_s_int8"


@pytest.mark.skipif(not MODEL.exists(), reason="export not installed")
def test_card_integrity_and_missing_windows(tmp_path):
    pytest.importorskip("onnxruntime")
    counter = LearnedStepCounter(MODEL)
    rec = make_recording(still(26 * 30, np.random.default_rng(0)), 26)
    # A whole missing window stays absent; an incomplete trailing window is skipped.
    rec = rec.with_data(rec.data.iloc[np.r_[0:260, 520:700]])
    assert len(counter(rec)) == 1
    target = tmp_path / "bad.onnx"
    target.write_bytes(b"changed")
    target.with_suffix(".card.json").write_text(MODEL.with_suffix(".card.json").read_text())
    with pytest.raises(ValueError, match="checksum"):
        LearnedStepCounter(target)
