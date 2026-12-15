"""Dashboard API: upload → job → day/trends views; stream start/stop with the simulator."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from distrimuse_imu_mobility.testing import synthetic_days

pytest.importorskip("fastapi")
from distrimuse_imu_mobility.config import load_config
from fastapi.testclient import TestClient

from movemore.server import create_app
from movemore.summaries import Workspace


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    ws = Workspace(tmp_path_factory.mktemp("ws"), load_config())
    recordings = tmp_path_factory.mktemp("recordings")
    with TestClient(
        create_app(ws, recordings=recordings)
    ) as c:  # one event loop for the whole module, like uvicorn
        yield c


@pytest.fixture(scope="module")
def three_day_csv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    fs = 20.0
    values = synthetic_days(3, fs, np.random.default_rng(4))
    idx = pd.Timestamp("2026-01-05") + pd.to_timedelta(np.arange(len(values)) / fs, unit="s")
    path = tmp_path_factory.mktemp("up") / "three_days.csv"
    pd.DataFrame(
        {
            "time": idx.strftime("%Y-%m-%d %H:%M:%S.%f"),
            "x": values[:, 0],
            "y": values[:, 1],
            "z": values[:, 2],
        }
    ).to_csv(path, index=False)
    return path


def test_upload_then_day_and_trends(client: TestClient, three_day_csv: Path) -> None:
    with three_day_csv.open("rb") as fh:
        job = client.post(
            "/api/uploads",
            data={"name": "Test Person"},
            files={"file": ("three_days.csv", fh, "text/csv")},
        ).json()
    deadline = time.time() + 300
    while job["state"] == "running" and time.time() < deadline:
        time.sleep(1)
        job = client.get(f"/api/jobs/{job['id']}").json()
    assert job["state"] == "done", job
    rid = job["resident"]
    people = client.get("/api/residents").json()["residents"]
    assert people[0]["id"] == rid and people[0]["days"] == 3

    day = client.get(f"/api/residents/{rid}/day/2026-01-06").json()
    assert day["metrics"]["steps"] > 10_000
    assert len(day["minutes"]["t"]) == 1440
    assert sum(day["hourly_steps"]["steps"]) == pytest.approx(day["metrics"]["steps"], rel=0.02)
    assert day["sleep_windows"] and day["bouts"]
    assert "explanation" in day["index"]

    trends = client.get(f"/api/residents/{rid}/trends").json()
    assert len(trends["t"]) == 3 and "mobility_index" in trends["series"]
    assert trends["message"]  # 3 days < baseline requirement → explanatory message
    json.dumps(trends)  # strictly JSON-serialisable (no NaN)


def test_gappy_short_recording_serialises(client: TestClient) -> None:
    """Minutes without samples (NaN ENMO) must still produce valid JSON."""
    idx = pd.date_range("2026-02-01 10:00", periods=20 * 60 * 10, freq="100ms")
    idx = idx[(idx < pd.Timestamp("2026-02-01 10:05")) | (idx > pd.Timestamp("2026-02-01 10:12"))]
    rng = np.random.default_rng(0)
    vals = np.tile([0.0, 0.0, 1.0], (len(idx), 1)) + rng.normal(0, 0.02, (len(idx), 3))
    path = client.app.state.recordings / "gappy.csv"  # type: ignore[attr-defined]
    pd.DataFrame(
        {
            "time": idx.strftime("%Y-%m-%d %H:%M:%S.%f"),
            "x": vals[:, 0],
            "y": vals[:, 1],
            "z": vals[:, 2],
        }
    ).to_csv(path, index=False)
    job = client.post("/api/import-recording", data={"name": "Gappy", "path": str(path)}).json()
    while job["state"] == "running":
        time.sleep(0.5)
        job = client.get(f"/api/jobs/{job['id']}").json()
    assert job["state"] == "done", job
    r = client.get("/api/residents/gappy/day/2026-02-01")
    assert r.status_code == 200
    assert None in r.json()["minutes"]["enmo"]


def test_stream_simulator_start_stop(client: TestClient) -> None:
    r = client.post("/api/stream/start", json={"source": "sim", "speed": 20})
    assert r.status_code == 200 and r.json()["source"] == "simulator"
    time.sleep(1.5)
    engine = client.app.state.engine  # type: ignore[attr-defined]
    snap = engine.snapshot()
    assert snap["status"]["state"] == "streaming"
    assert len(snap["samples"]["t"]) > 100
    assert client.post("/api/stream/stop").json()["ok"]


def test_bad_requests(client: TestClient) -> None:
    assert client.post("/api/stream/start", json={"source": "nope"}).status_code == 400
    start = client.post
    assert start("/api/stream/start", json={"source": "replay", "path": "nope"}).status_code == 404
    outside = {"source": "replay", "path": "/etc/hosts"}
    assert start("/api/stream/start", json=outside).status_code == 403
    assert client.delete("/api/residents/..").status_code in {404, 405}
    assert client.get("/api/residents/unknown/trends").status_code == 404


def test_nhanes_catalog_imports_study_days(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw_root = tmp_path / "raw"
    archive = raw_root / "raw80_g" / "63336.tar.bz2"
    archive.parent.mkdir(parents=True)
    archive.touch()
    monkeypatch.setenv("MOBILITY_DATA_NHANES", str(raw_root))

    cache = tmp_path / "study"
    cache.mkdir()
    golden = Path(__file__).parent / "fixtures" / "golden" / "workspace"
    daily = pd.read_parquet(next(golden.rglob("daily.parquet")))
    native = json.loads(
        daily.rename_axis("date").reset_index().to_json(orient="records", date_format="iso")
    )
    learned = [
        {"date": row["date"], "steps": 42, "steps_backend": "learned:sentimo_edge_s_int8"}
        for row in native
    ]
    (cache / "62174.json").write_text(
        json.dumps(
            {
                "SEQN": 62174,
                "n_valid_days": int(daily["valid_day"].sum()),
                "daily_native": native,
                "daily_learned": learned,
            }
        )
    )
    (cache / "62175.json").write_text('{"SEQN": 62175, "error": "failed"}')

    ws = Workspace.default(load_config(), tmp_path / "workspace")
    app = create_app(
        ws,
        recordings=tmp_path / "recordings",
        nhanes_cache=cache,
        nhanes_study=tmp_path / "none.csv",
    )
    with TestClient(app) as c:
        catalog = c.get("/api/nhanes").json()
        assert [row["seqn"] for row in catalog["raw"]] == [63336]
        assert [row["seqn"] for row in catalog["study"]] == [62174]
        assert c.post("/api/nhanes/study/62175").status_code == 404

        job = c.post("/api/nhanes/study/62174").json()
        deadline = time.monotonic() + 5
        while job["state"] == "running" and time.monotonic() < deadline:
            time.sleep(0.05)
            job = c.get(f"/api/jobs/{job['id']}").json()
        assert job["state"] == "done", job
        rid = job["resident"]
        date = daily.index[0].date().isoformat()
        day = c.get(f"/api/residents/{rid}/day/{date}").json()
        assert day["metrics"]["steps"] == 42
        assert "minutes" not in day
        assert c.get(f"/api/residents/{rid}/trends").status_code == 200
        assert c.post("/api/nhanes/study/62174").json() == {"state": "done", "resident": rid}
        assert c.get("/api/nhanes").json()["study"][0]["resident"] == rid


def test_nhanes_profile_compares_within_age_band_and_sex(tmp_path: Path) -> None:
    from movemore.nhanes_profiles import COMPONENT_LABEL, HEALTH, StudyProfiles

    rng = np.random.default_rng(0)
    n = 40
    table = pd.DataFrame(
        {
            "SEQN": np.arange(70000, 70000 + n),
            "included": True,
            "RIDAGEYR": np.repeat([65, 75], n // 2),
            "RIAGENDR": np.tile([1, 2], n // 2),
            "BMXBMI": 27.0,
            "n_valid_days": 7,
            "mi_pop": np.linspace(30, 70, n),
            "limited": np.tile([0.0, 1.0, np.nan, 0.0], n // 4),
            "hospital_stay": 0.0,
            "MORTSTAT": 1,
            "PERMTH_EXM": 50,
            "UCOD_LEADING": "001",
        }
    )
    for c in COMPONENT_LABEL:
        table[c] = rng.normal(size=n)
    for c, *_ in HEALTH:
        table[c] = rng.uniform(size=n)
    study = tmp_path / "person_level.csv"
    table.to_csv(study, index=False)
    ws = Workspace.default(load_config(), tmp_path / "workspace")
    app = create_app(
        ws, recordings=tmp_path / "recordings", nhanes_cache=tmp_path, nhanes_study=study
    )
    with TestClient(app) as c:
        assert c.get("/api/nhanes/profile/1").status_code == 404
        response = c.get("/api/nhanes/profile/70039")
        assert response.status_code == 200
        assert not {"MORTSTAT", "PERMTH_EXM", "UCOD_LEADING"} & set(response.text.split('"'))
        p = response.json()
        # the highest index among the ten women aged 70-79 beats the other nine of them
        assert (p["band"], p["female"], p["n_band"]) == ("70–79", True, 10)
        assert p["mi_pop_better_than_band"] == 90.0
        assert len(p["components"]) == len(load_config().index.components)
        assert [h["id"] for h in p["health"]] == [c for c, *_ in HEALTH]

    # the shareable single-file export holds every included person and no mortality column
    import importlib.util

    script = Path(__file__).parents[1] / "scripts" / "export_nhanes_profiles.py"
    spec = importlib.util.spec_from_file_location("export_nhanes_profiles", script)
    assert spec and spec.loader
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)
    data = export.build(StudyProfiles(study, load_config().index))
    assert len(data["people"]) == n and len(data["groups"]) == 4
    assert "MORTSTAT" not in json.dumps(data) and "UCOD" not in json.dumps(data)
    assert "/*DATA*/null" in export.TEMPLATE.read_text()


def test_dashboard_export_is_self_contained(tmp_path: Path) -> None:
    import base64
    import gzip
    import importlib.util
    import re
    import shutil

    script = Path(__file__).parents[1] / "scripts" / "export_dashboard.py"
    spec = importlib.util.spec_from_file_location("export_dashboard", script)
    assert spec and spec.loader
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)

    golden = Path(__file__).parent / "fixtures" / "golden" / "workspace"
    shutil.copytree(golden, tmp_path / "workspace")
    ws = Workspace(tmp_path / "workspace", load_config())
    with TestClient(create_app(ws, nhanes_study=tmp_path / "none.csv")) as c:
        data = export.collect(c, None)
    html = export.page(data)
    rid = data["responses"]["/api/residents"]["residents"][0]["id"]
    assert f"/api/residents/{rid}/trends" in data["responses"]
    assert rid in data["latest_day"]
    assert "/static/" not in html  # nothing loaded from the server
    ward = data["responses"]["/api/ward"]
    assert [r["id"] for r in ward["residents"]] == [rid]
    assert ward["residents"][0]["level"] in {"attention", "watch", "ok"}
    assert "/api/ward?group=All" in data["responses"]
    blob = re.search(r'id="offline-data">([^<]+)<', html)[1]
    assert json.loads(gzip.decompress(base64.b64decode(blob))) == json.loads(json.dumps(data))
