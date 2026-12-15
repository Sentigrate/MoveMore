"""MoveMore sensor page: sync jobs around ``imm-logger``, with a fake logger instead of Bluetooth.

The fake replays the JSON events of a real sync (2026-10-19) and records which commands ran.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("fastapi")
from distrimuse_imu_mobility.config import load_config
from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter
from fastapi.testclient import TestClient
from test_movemore import KEY, _hours_of_samples

from movemore.movemore import create_movemore_app
from movemore.summaries import Workspace


def ev(event: str, **fields: object) -> str:
    return json.dumps({"event": event, **fields})


STATUS = {
    "name": "Movesense 000000000123",
    "state": "logging",
    "battery_pct": 90,
    "battery_mv": 2809,
    "logs": [{"id": 1, "size_kb": 89085, "modified": 1792390540}],
}
SYNC_LINES = [
    ev("found", name="Movesense 000000000123", logs=1, new=1, battery_pct=90),
    ev("progress", log=1, pct=25, mb=21.8, kb_s=43.0),
    ev("progress", log=1, pct=50, mb=43.5, kb_s=43.0),
    ev("progress", log=1, pct=100, mb=87.1, kb_s=43.0),
    ev(
        "log",
        log=1,
        samples=6091370,
        rate_hz=26.96,
        span="2026-10-16 15:36:23 → 2026-10-19 06:21:47 UTC (62.76 h)",
        gaps=1,
        skipped_paths=[],
    ),
    ev("done", folder="recordings/week"),
]


class FakeLogger:
    """Stands in for ``imm-logger``: scripted lines and exit codes per command."""

    def __init__(self, **codes: int) -> None:
        self.calls: list[list[str]] = []
        self.codes = codes
        self.lines: dict[str, list[str]] = {
            "stop": [ev("stopped", was_logging=True, logs=[])],
            "start": [ev("logging", name="Movesense 000000000123", already=False, rate_hz=26)],
            "status": [ev("status", **STATUS)],
            "sync": SYNC_LINES,
        }
        self.hold_sync: threading.Event | None = None  # block the sync after 50 %

    def __call__(
        self, args: list[str], on_line: Callable[[str], None], cancel: threading.Event
    ) -> int:
        self.calls.append(args)
        cmd = next(a for a in args if a in self.lines)
        for line in self.lines[cmd]:
            on_line(line)
            if cmd == "sync" and self.hold_sync is not None and '"pct": 50' in line:
                while not self.hold_sync.wait(0.05):
                    if cancel.is_set():
                        return 1
        return self.codes.get(cmd, 0)

    def commands(self) -> list[str]:
        return [next(a for a in c if a in self.lines) for c in self.calls]


def make_client(tmp_path: Path, logger: FakeLogger) -> TestClient:
    recs = tmp_path / "recordings"
    folder = recs / "week"
    w = RecordingWriter(folder, "Movesense test", 26.0)
    w.write(_hours_of_samples(pd.Timestamp("2026-10-04 08:00"), 2.0, 26.0))
    w.close()
    meta = json.loads((folder / "session.json").read_text())
    (folder / "session.json").write_text(json.dumps({**meta, "timezone": "UTC"}))
    (folder / "logger_sync.json").write_text(json.dumps({"imported": {}}))
    ws = Workspace(tmp_path / "ws", load_config())
    client = TestClient(create_movemore_app(ws, KEY, recordings=recs, sensor_runner=logger))
    client.cookies.set("mm_key", KEY)
    return client


def wait(
    client: TestClient, job: dict, until: Callable[[dict], bool], timeout: float = 120
) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/me/sensor/jobs/{job['id']}").json()
        if until(job):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job did not reach the wanted state: {job['state']} {job['message']}")


def finished(job: dict) -> bool:
    return job["state"] != "running"


def test_status_job_reads_the_sensor_and_remembers_it(tmp_path: Path) -> None:
    logger = FakeLogger()
    logger.lines["status"] = [ev("waiting", elapsed_s=10, reason="x"), ev("status", **STATUS)]
    with make_client(tmp_path, logger) as c:
        info = c.get("/api/me/sensor").json()
        assert info["folder"] == "week" and info["status"] is None and info["job"] is None
        assert info["last_sync"]["hours"] == pytest.approx(2.0, abs=0.1)
        job = c.post("/api/me/sensor/jobs", json={"action": "status"}).json()
        job = wait(c, job, finished)
        assert job["state"] == "done" and job["result"]["battery_pct"] == 90
        assert "event" not in job["result"]
        assert logger.calls == [["status", "--json"]]
        again = c.get("/api/me/sensor").json()  # survives for the next visit
        assert (
            again["status"]["state"] == "logging" and again["status"]["logs"][0]["size_kb"] == 89085
        )


def test_sync_stops_downloads_restarts_then_imports(tmp_path: Path) -> None:
    logger = FakeLogger()
    logger.hold_sync = threading.Event()
    with make_client(tmp_path, logger) as c:
        job = c.post("/api/me/sensor/jobs", json={"action": "sync"}).json()
        assert [s["key"] for s in job["steps"]] == ["stop", "download", "start", "import"]
        mid = wait(c, job, lambda j: (j["download"] or {}).get("pct") == 50)
        assert mid["phase"] == "downloading" and mid["download"]["total_mb"] == pytest.approx(87.0)
        assert mid["download"]["eta_s"] == pytest.approx(43.5 * 1024 / 43, rel=0.01)
        assert 0.2 < mid["progress"] < 0.5
        logger.hold_sync.set()
        job = wait(c, job, finished)
        assert job["state"] == "done", job["message"]
        assert logger.commands() == ["stop", "sync", "start"]  # logging is back before the import
        sync_args = logger.calls[1]
        assert "--json" in sync_args and "--erase" not in sync_args
        assert sync_args[sync_args.index("--out") + 1].endswith("week")
        assert all(s["state"] == "done" for s in job["steps"])
        assert job["result"]["logs"][0]["samples"] == 6091370 and job["result"]["restarted"] is True
        assert job["result"]["battery_pct"] == 90 and job["progress"] == 1.0
        person = c.get("/api/me").json()["person"]
        assert person["name"] == "Me" and person["days"] >= 1  # imported into the workspace
        assert c.get("/api/me/sensor").json()["job"]["state"] == "done"


def test_erase_is_only_asked_for_with_a_sync_and_goes_through_the_command(tmp_path: Path) -> None:
    logger = FakeLogger()
    logger.lines["sync"] = [
        *SYNC_LINES,
        ev("erased", erased=True),
    ]
    with make_client(tmp_path, logger) as c:
        bad = c.post("/api/me/sensor/jobs", json={"action": "status", "erase": True})
        assert bad.status_code == 400
        job = c.post("/api/me/sensor/jobs", json={"action": "sync", "erase": True}).json()
        assert [s["key"] for s in job["steps"]][:3] == ["stop", "download", "erase"]
        job = wait(c, job, finished)
        assert job["state"] == "done" and job["result"]["erased"] is True
        assert "--erase" in logger.calls[1]
        assert {s["key"]: s["state"] for s in job["steps"]}["erase"] == "done"


def test_one_job_at_a_time_and_cancel(tmp_path: Path) -> None:
    logger = FakeLogger()
    logger.hold_sync = threading.Event()
    with make_client(tmp_path, logger) as c:
        job = c.post("/api/me/sensor/jobs", json={"action": "sync"}).json()
        wait(c, job, lambda j: (j["download"] or {}).get("pct") == 50)
        assert c.post("/api/me/sensor/jobs", json={"action": "status"}).status_code == 409
        assert c.post(f"/api/me/sensor/jobs/{job['id']}/cancel").json()["ok"]
        job = wait(c, job, finished)
        assert job["state"] == "cancelled" and "stopped logging" in job["hint"]
        assert logger.commands() == ["stop", "sync"]  # nothing ran after the cancel
        assert c.post("/api/me/sensor/jobs/nope/cancel").status_code == 404
        assert c.post("/api/me/sensor/jobs", json={"action": "status"}).status_code == 200


def test_failures_explain_themselves(tmp_path: Path) -> None:
    logger = FakeLogger(stop=134)  # macOS kills a program without Bluetooth permission
    with make_client(tmp_path / "a", logger) as c:
        job = wait(c, c.post("/api/me/sensor/jobs", json={"action": "sync"}).json(), finished)
        assert job["state"] == "error" and "uv run imm-movemore" in job["message"]
        assert logger.commands() == ["stop"]

    logger = FakeLogger(status=1)
    logger.lines["status"] = [ev("error", message="no Movesense 000000000123 found within 30 s")]
    with make_client(tmp_path / "b", logger) as c:
        job = wait(c, c.post("/api/me/sensor/jobs", json={"action": "status"}).json(), finished)
        assert job["state"] == "error" and "no Movesense 000000000123 found" in job["message"]
        assert c.get("/api/me/sensor").json()["status"] is None

    logger = FakeLogger(start=1)
    with make_client(tmp_path / "c", logger) as c:  # sync fine, the sensor did not restart
        job = wait(c, c.post("/api/me/sensor/jobs", json={"action": "sync"}).json(), finished)
        assert job["state"] == "done" and job["result"]["restarted"] is False
        assert "did not start logging" in job["message"]


def test_bluetooth_off_is_named_and_does_not_blame_the_sensor(tmp_path: Path) -> None:
    off = (
        "[BleakBluetoothNotAvailableError: ('Bluetooth device is turned off', "
        "<BleakBluetoothNotAvailableReason.POWERED_OFF: 3>)]"
    )
    lines = [
        ev("waiting", elapsed_s=0, reason=off),
        ev("error", message=f"could not connect {off}"),
    ]
    logger = FakeLogger(status=1, stop=1)
    logger.lines["status"] = logger.lines["stop"] = lines
    with make_client(tmp_path, logger) as c:
        job = wait(c, c.post("/api/me/sensor/jobs", json={"action": "status"}).json(), finished)
        assert job["state"] == "error" and "Bluetooth is turned off" in job["message"]
        assert job["hint"] is None  # a status check changes nothing on the sensor
        job = wait(c, c.post("/api/me/sensor/jobs", json={"action": "sync"}).json(), finished)
        assert "Bluetooth is turned off" in job["message"] and job["hint"] is None  # stop failed

    denied = FakeLogger(status=1)
    denied.lines["status"] = [ev("error", message="BleakBluetoothNotAvailableReason.UNAUTHORIZED")]
    with make_client(tmp_path / "denied", denied) as c:
        job = wait(c, c.post("/api/me/sensor/jobs", json={"action": "status"}).json(), finished)
        assert "not allowed this program to use Bluetooth" in job["message"]


def test_sensor_endpoints_need_the_access_key(tmp_path: Path) -> None:
    with make_client(tmp_path, FakeLogger()) as c:
        c.cookies.clear()
        assert c.get("/api/me/sensor").status_code == 401
        assert c.post("/api/me/sensor/jobs", json={"action": "status"}).status_code == 401
