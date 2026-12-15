"""Learned-model imports and per-regime measurement provenance."""

import json

import numpy as np
import pandas as pd
import pytest
from distrimuse_imu_mobility.testing import make_recording, still

from movemore.settings import RESOURCE_ROOT, app_config
from movemore.summaries import Workspace

MODEL = RESOURCE_ROOT / "models/sentimo_edge_s_int8.onnx"


def test_index_baselines_separate_measurement_regimes(tmp_path, monkeypatch):
    import movemore.storage as store

    cfg = app_config()
    ws = Workspace(tmp_path, cfg)
    (tmp_path / "p").mkdir()
    daily = pd.DataFrame(
        {
            "config_version": ["0.2.1"] * 8 + ["0.3.0"] * 8,
            "steps_backend": ["native"] * 8 + ["learned:sentimo_edge_s_int8"] * 8,
            "steps": [100] * 8 + [80] * 8,
        },
        index=pd.date_range("2026-01-01", periods=16),
    )
    monkeypatch.setattr(ws, "daily", lambda rid: daily)
    groups = []

    def score(frame, cfg):
        groups.append(frame.copy())
        return frame[["subject_id"]].assign(mobility_index=50.0)

    monkeypatch.setattr(store, "compute_index", score)
    ws.reindex("p")
    assert [len(g) for g in groups] == [8, 8]
    assert all(len(set(g.steps_backend)) == 1 for g in groups)
    assert len(pd.read_parquet(tmp_path / "p/index.parquet")) == 16
    card = json.loads(MODEL.with_suffix(".card.json").read_text())
    assert card["selection"]["selection_split"] == "validation"


@pytest.mark.skipif(not MODEL.exists(), reason="export not installed")
def test_research_model_import_and_metric_provenance(tmp_path):
    pytest.importorskip("onnxruntime")
    cfg = app_config()
    ws = Workspace(tmp_path, cfg)
    rec = make_recording(still(26 * 120, np.random.default_rng(5)), 26)
    rid = ws.import_recording(rec, "New model test", assume_worn=True)
    daily = ws.daily(rid)
    assert daily.config_version.tolist() == ["0.4.0"]
    assert daily.steps_backend.tolist() == ["learned:sentimo_edge_s_int8"]
    assert daily.steps.iloc[0] >= 0
    day = ws.day(rid, str(daily.index[0].date()))
    assert day["metrics"]["steps_backend"] == "learned:sentimo_edge_s_int8"
    # API charts round for display; stored metric aggregates retain expected counts.
    minute_file = next((tmp_path / rid / "uploads").glob("*/minutes.parquet"))
    assert pd.read_parquet(minute_file).steps.sum() == pytest.approx(daily.steps.iloc[0])
    assert sum(day["hourly_steps"]["steps"]) == round(daily.steps.iloc[0])
