"""Package boundary, resource resolution and the golden workspace and metric outputs."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from distrimuse_imu_mobility.pipeline import compute_recording
from distrimuse_imu_mobility.schema import AccelRecording
from fastapi.testclient import TestClient

from movemore.movemore import create_movemore_app
from movemore.settings import RESOURCE_ROOT, STATIC, AppPaths, app_config
from movemore.summaries import Workspace

FIXTURE = Path(__file__).parent / "fixtures" / "golden"


def test_api_responses_on_golden_workspace(tmp_path):
    root = tmp_path / "workspace"
    shutil.copytree(FIXTURE / "workspace", root)
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    ws = Workspace(root, app_config(personal=False))
    with TestClient(
        create_movemore_app(ws, "test", recordings=tmp_path / "recordings"),
        cookies={"mm_key": "test"},
    ) as client:
        for url, expected in json.loads((FIXTURE / "expected.json").read_text()).items():
            response = client.get(url)
            assert response.status_code == 200
            assert response.json() == expected
    after = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert after == before


def test_native_pipeline_matches_golden_outputs():
    n = 26 * 120
    t = np.arange(n) / 26
    values = np.column_stack(
        (0.1 * np.sin(2 * np.pi * 0.9 * t), np.zeros(n), 1 + 0.25 * np.sin(2 * np.pi * 1.8 * t))
    )
    recording = AccelRecording(
        pd.DataFrame(
            values,
            index=pd.Timestamp("2026-01-05") + pd.to_timedelta(t, unit="s"),
            columns=["x", "y", "z"],
        ),
        26,
        "compat",
    )
    result = compute_recording(recording, app_config(personal=False), assume_worn=True)
    for name in ("minutes", "daily", "nights", "bouts", "step_windows"):
        actual = getattr(result, name).copy()
        expected = pd.read_parquet(FIXTURE / f"{name}.parquet")
        # Parquet changes the resolution of all-NaT datetime columns.
        for frame in (actual, expected):
            for column in frame:
                if pd.api.types.is_datetime64_any_dtype(frame[column]):
                    frame[column] = frame[column].dt.as_unit("ns")
        # Floating-point results differ across platforms in the last digits (macOS vs Linux).
        pd.testing.assert_frame_equal(actual, expected, check_freq=False, rtol=1e-9, atol=1e-12)


def test_path_precedence(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("IMM_WORKSPACE", raising=False)
    monkeypatch.delenv("IMM_RECORDINGS", raising=False)
    assert AppPaths.resolve() == AppPaths(tmp_path / "workspace", tmp_path / "recordings")
    monkeypatch.setenv("IMM_WORKSPACE", "env-ws")
    monkeypatch.setenv("IMM_RECORDINGS", "env-rec")
    assert AppPaths.resolve() == AppPaths(tmp_path / "env-ws", tmp_path / "env-rec")
    assert AppPaths.resolve("flag-ws", "flag-rec") == AppPaths(
        tmp_path / "flag-ws", tmp_path / "flag-rec"
    )


def test_resources_outside_checkout(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    cfg = app_config()
    assert cfg.version == "0.4.0"
    model = Path(cfg.steps.learned_model)
    assert model.is_absolute()
    deployment = json.loads(
        (RESOURCE_ROOT / "models/sentimo_edge_s_int8.deployment.json").read_text()
    )
    # Public source builds omit restricted research weights; local authorized builds stage them.
    if model.is_file():
        assert hashlib.sha256(model.read_bytes()).hexdigest() == deployment["model_sha256"]
    assert (
        hashlib.sha256(model.with_suffix(".card.json").read_bytes()).hexdigest()
        == deployment["model_card_sha256"]
    )
    assert (STATIC / "movemore/app.js").is_file()
    assert app_config(personal=False).steps.backend == "native"


@pytest.mark.parametrize("module_name", ["movemore", "server"])
def test_launch_commands_resolve_paths(monkeypatch, tmp_path, module_name):
    import uvicorn

    from movemore import movemore, server

    module = {"movemore": movemore, "server": server}[module_name]
    run = Mock()
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.chdir(tmp_path)
    module.main(["--workspace", "data", "--recordings", "sensor"])
    app = run.call_args.args[0]
    assert app.state.workspace.root == tmp_path / "data"
    assert run.call_args.kwargs["port"] == (8766 if module_name == "movemore" else 8765)
    endpoint = "/api/me" if module_name == "movemore" else "/api/recordings"
    field = "recordings_folder" if module_name == "movemore" else "folder"
    with TestClient(app, cookies={"mm_key": "unused"}) as client:
        # TestClient is remote to the access guard; exercise the loopback bypass explicitly.
        client.headers["cookie"] = (
            "mm_key=" + (tmp_path / "data/movemore_token").read_text().strip()
            if module_name == "movemore"
            else ""
        )
        assert client.get(endpoint).json()[field] == str(tmp_path / "sensor")


def test_sensor_subprocess_uses_installed_engine(monkeypatch):
    from movemore import sensor

    proc = Mock()
    proc.stdout.fileno.return_value = 1
    proc.wait.return_value = 0
    popen = Mock(return_value=proc)
    monkeypatch.setattr(sensor.subprocess, "Popen", popen)
    cancel = threading.Event()
    cancel.set()
    assert sensor.subprocess_runner(["status"], lambda line: None, cancel) == 0
    assert popen.call_args.args[0] == [
        sys.executable,
        "-u",
        "-m",
        "distrimuse_imu_mobility.cli.logger",
        "status",
    ]
    assert "cwd" not in popen.call_args.kwargs
    proc.terminate.assert_called_once()


def test_resident_dir_rejects_path_components(tmp_path: Path) -> None:
    from distrimuse_imu_mobility.config import load_config

    ws = Workspace(tmp_path, load_config())
    assert ws.resident_dir("anna") == tmp_path / "anna"
    for bad in ("..", ".", "", "a/b", "../x"):
        with pytest.raises(ValueError):
            ws.resident_dir(bad)
