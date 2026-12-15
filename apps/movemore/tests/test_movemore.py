"""MoveMore API: access key, day/period/goals payloads, import by recording name only."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("fastapi")
from distrimuse_imu_mobility.config import load_config
from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples
from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter
from distrimuse_imu_mobility.testing import T0, make_recording, still, synthetic_days, walking
from fastapi.testclient import TestClient

from movemore.movemore import create_movemore_app
from movemore.summaries import Workspace

KEY = "test-key"


@pytest.fixture(scope="module")
def ws(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    ws = Workspace(tmp_path_factory.mktemp("ws"), load_config())
    rec = make_recording(synthetic_days(3, 20.0, np.random.default_rng(4)), 20.0, subject="me")
    ws.import_recording(rec, "Me")
    return ws


@pytest.fixture(scope="module")
def client(ws: Workspace, tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    recs = tmp_path_factory.mktemp("recordings")
    (recs / "week1").mkdir()
    (recs / "week1" / "session.json").write_text(json.dumps({"samples": 0}))
    with TestClient(create_movemore_app(ws, KEY, recordings=recs)) as c:
        yield c


def test_access_key_needed_from_other_devices(client: TestClient) -> None:
    client.cookies.clear()
    assert client.get("/api/me").status_code == 401  # TestClient is not a loopback client
    assert client.get("/").status_code == 200  # the page itself shows a "scan the QR" screen
    client.get("/?key=wrong", follow_redirects=False)
    assert client.get("/api/me").status_code == 401
    r = client.get(f"/?key={KEY}", follow_redirects=False)
    assert r.status_code == 303 and "mm_key" in r.cookies
    assert client.get("/api/me").status_code == 200
    manifest = client.get("/manifest.webmanifest").json()
    assert manifest["start_url"] == f"/?key={KEY}"


def test_loopback_bypass_ignores_proxied_requests(ws: Workspace) -> None:
    # `tailscale serve` connects from 127.0.0.1: only direct loopback may skip the key
    with TestClient(create_movemore_app(ws, KEY), client=("127.0.0.1", 50000)) as c:
        assert c.get("/api/me").status_code == 200
        for h in ({"X-Forwarded-For": "100.64.0.2"}, {"Tailscale-User-Login": "me@example.com"}):
            assert c.get("/api/me", headers=h).status_code == 401
        https = {"X-Forwarded-Proto": "https"}
        r = c.get(f"/?key={KEY}", headers=https, follow_redirects=False)
        assert "secure" in r.headers["set-cookie"].lower()
        r = c.get(f"/?key={KEY}", follow_redirects=False)
        assert "secure" not in r.headers["set-cookie"].lower()


@pytest.fixture
def authed(client: TestClient) -> TestClient:
    client.cookies.set("mm_key", KEY)
    return client


def test_day_and_period_are_strict_json(authed: TestClient) -> None:
    me = authed.get("/api/me").json()
    assert me["person"]["id"] == "me"
    day = authed.get("/api/me/day/2026-01-06").json()
    assert day["metrics"]["steps"] > 10_000
    assert day["sitting"]["longest_sitting_min"] is not None
    assert "brisk_min" in day["sitting"] and "usual" in day
    json.dumps(day, allow_nan=False)

    start = str(T0.date())
    per = authed.get("/api/me/period", params={"start": start, "end": "2026-01-11"}).json()
    assert len(per["days"]) == 7 and len(per["hourly"]["enmo"]) == 7
    assert all(len(row) == 24 for row in per["hourly"]["enmo"])
    assert per["days"][1]["has_data"] and per["days"][1]["brisk_min"] is not None
    assert not per["days"][6]["has_data"]
    assert per["summary"]["total_steps"] > 20_000
    json.dumps(per, allow_nan=False)

    assert (
        authed.get("/api/me/period", params={"start": start, "end": "2026-12-31"}).status_code
        == 400
    )
    assert authed.get("/api/me/day/not-a-date").status_code == 400


def test_goals_defaults_update_and_limits(authed: TestClient) -> None:
    goals = authed.get("/api/me/goals").json()["goals"]
    assert goals["steps"] == 6000 and goals["active_min_week"] == 150
    r = authed.put("/api/me/goals", json={"goals": {"steps": 7500}})
    assert r.status_code == 200 and r.json()["goals"]["steps"] == 7500
    assert authed.get("/api/me/goals").json()["goals"]["steps"] == 7500
    assert authed.put("/api/me/goals", json={"goals": {"steps": 10}}).status_code == 400
    assert authed.put("/api/me/goals", json={"goals": {"nope": 1}}).status_code == 400


def test_import_only_by_recording_name(authed: TestClient, tmp_path: Path) -> None:
    listed = authed.get("/api/me/recordings").json()["recordings"]
    assert [r["name"] for r in listed] == ["week1"]
    for bad in ("../ws", "/etc", "week1/../..", ".hidden"):
        assert authed.post("/api/me/import", json={"name": bad}).status_code in (400, 404)
    assert authed.post("/api/me/import", json={"name": "missing"}).status_code == 404


def test_workouts_count_toward_goals_and_not_as_sitting(authed: TestClient) -> None:
    before = authed.get("/api/me/day/2026-01-06").json()["sitting"]
    ride = authed.post(
        "/api/me/workouts",
        json={"date": "2026-01-06", "start": "13:00", "duration_min": 120, "type": "cycling"},
    ).json()
    assert ride["intensity"] == "moderate"  # default for the type
    gym = authed.post(
        "/api/me/workouts",
        json={"date": "2026-01-06", "start": "18:00", "duration_min": 45, "type": "strength"},
    ).json()
    after = authed.get("/api/me/day/2026-01-06").json()
    assert [w["type"] for w in after["workouts"]] == ["cycling", "strength"]
    sit = after["sitting"]
    assert sit["workout_min"] == 120  # strength has its own goal, not brisk minutes
    assert sit["brisk_min"] == sit["brisk_sensor_min"] + 120
    assert sit["brisk_sensor_min"] <= before["brisk_sensor_min"]  # no double counting
    assert sit["sitting_min"] <= before["sitting_min"]

    # a day without sensor data still counts a logged workout
    run = authed.post(
        "/api/me/workouts",
        json={"date": "2026-01-20", "start": "08:00", "duration_min": 30, "type": "running"},
    ).json()
    row = authed.get("/api/me/period", params={"start": "2026-01-20", "end": "2026-01-20"}).json()
    assert row["days"][0]["brisk_min"] == 60  # vigorous minutes count double (WHO 2020)
    week = authed.get("/api/me/period", params={"start": "2026-01-05", "end": "2026-01-11"}).json()
    assert sum(d["strength_sessions"] for d in week["days"]) == 1
    json.dumps(week, allow_nan=False)

    bad = {"date": "2026-01-06", "start": "25:00", "duration_min": 10, "type": "cycling"}
    assert authed.post("/api/me/workouts", json=bad).status_code == 400
    bad = {"date": "2026-01-06", "start": "10:00", "duration_min": 10, "type": "flying"}
    assert authed.post("/api/me/workouts", json=bad).status_code == 400
    for w in (ride, gym, run):
        assert authed.delete(f"/api/me/workouts/{w['id']}").json()["ok"]
    assert authed.delete("/api/me/workouts/nope").status_code == 404


def test_care_overview_and_mode(authed: TestClient) -> None:
    assert authed.post("/api/me/mode", json={"mode": "care"}).json()["ok"]
    assert authed.get("/api/me").json()["mode"] == "care"
    assert authed.post("/api/me/mode", json={"mode": "boss"}).status_code == 400
    ward = authed.get("/api/care/overview").json()
    assert ward["group"] == "Other" and len(ward["residents"]) == 1
    r = ward["residents"][0]
    assert r["level"] in ("attention", "watch", "ok")
    assert len(r["series"]["dates"]) == 28 and r["last_day"] == ward["as_of"]
    assert r["wear_days_7d"] >= 2
    json.dumps(ward, allow_nan=False)
    authed.post("/api/me/mode", json={"mode": "personal"})


def test_cycling_steps_are_removed_but_walking_and_drinks_are_not(authed: TestClient) -> None:
    day = "2026-01-06"
    base = authed.get(f"/api/me/day/{day}").json()
    base_steps = base["metrics"]["steps"]
    assert base["steps_removed"] == 0
    ride = authed.post(
        "/api/me/workouts",
        json={"date": day, "start": "09:00", "duration_min": 180, "type": "cycling"},
    ).json()
    cycled = authed.get(f"/api/me/day/{day}").json()
    row = authed.get("/api/me/period", params={"start": day, "end": day}).json()["days"][0]
    assert cycled["steps_removed"] > 0
    assert cycled["metrics"]["steps"] == pytest.approx(base_steps - cycled["steps_removed"])
    assert row["steps"] + row["steps_removed"] == pytest.approx(row["steps_sensor"])
    assert sum(cycled["hourly_steps"]["steps"]) == pytest.approx(cycled["metrics"]["steps"], abs=3)
    assert sum(cycled["minutes"]["steps"]) == pytest.approx(cycled["metrics"]["steps"], abs=3)

    # walking keeps the sensor's steps; an evening with drinks hides neither steps nor sitting
    walk = authed.post(
        "/api/me/workouts",
        json={"date": day, "start": "14:00", "duration_min": 60, "type": "walking"},
    ).json()
    before = authed.get(f"/api/me/day/{day}").json()
    drinks = authed.post(
        "/api/me/workouts",
        json={"date": day, "start": "18:00", "duration_min": 300, "type": "drinks"},
    ).json()
    assert drinks["intensity"] == "light"
    after = authed.get(f"/api/me/day/{day}").json()
    assert after["metrics"]["steps"] == before["metrics"]["steps"]
    assert after["sitting"]["sitting_min"] == before["sitting"]["sitting_min"]
    assert (
        after["sitting"]["brisk_min"] == before["sitting"]["brisk_min"]
    )  # light: no brisk minutes

    # the next night is flagged, and only the next one
    nxt = authed.get("/api/me/period", params={"start": day, "end": "2026-01-08"}).json()["days"]
    assert [d["after_drinks"] for d in nxt] == [False, True, False]
    for w in (ride, walk, drinks):
        assert authed.delete(f"/api/me/workouts/{w['id']}").json()["ok"]
    assert authed.get(f"/api/me/day/{day}").json()["metrics"]["steps"] == base_steps
    types = authed.get("/api/me/workout-types").json()
    assert types["context"] == ["commute", "drinks"] and "drinks" in types["types"]


def _hours_of_samples(start: pd.Timestamp, hours: float, fs: float) -> TimedSamples:
    """Quiet wrist with a 5 minute walk every 20 minutes, stamped from ``start`` (local = UTC)."""
    rng = np.random.default_rng(3)
    n = int(hours * 3600 * fs)
    acc = still(n, rng)
    for first in range(0, n, int(20 * 60 * fs)):
        k = min(int(5 * 60 * fs), n - first)
        acc[first : first + k] = walking(k, fs, rng)
    t0 = int(start.tz_localize("UTC").value // 1000)
    t = t0 + np.round(np.arange(n) * 1e6 / fs).astype(np.int64)
    return TimedSamples(t, acc, np.zeros((n, 3)), False)


def _wait(client: TestClient, job: dict) -> dict:
    deadline = time.time() + 300
    while job["state"] == "running" and time.time() < deadline:
        time.sleep(0.5)
        job = client.get(f"/api/me/jobs/{job['id']}").json()
    return job


def test_recording_folder_can_be_imported_again_after_a_new_sync(tmp_path: Path) -> None:
    recs, folder = tmp_path / "recordings", tmp_path / "recordings" / "week"
    start, fs = pd.Timestamp("2026-10-04 08:00"), 26.0
    w = RecordingWriter(folder, "Movesense test", fs)
    w.write(_hours_of_samples(start, 2.0, fs))
    w.close()
    meta = json.loads((folder / "session.json").read_text())
    (folder / "session.json").write_text(json.dumps({**meta, "timezone": "UTC"}))

    ws2 = Workspace(tmp_path / "ws", load_config())
    with TestClient(create_movemore_app(ws2, KEY, recordings=recs)) as c:
        c.cookies.set("mm_key", KEY)
        row = c.get("/api/me/recordings").json()["recordings"][0]
        assert (row["name"], row["imported"], row["update"]) == ("week", False, False)

        assert _wait(c, c.post("/api/me/import", json={"name": "week"}).json())["state"] == "done"
        row = c.get("/api/me/recordings").json()["recordings"][0]
        assert (row["imported"], row["update"]) == (True, False)  # nothing new: no second import
        first_end = ws2._concat("me", "minutes.parquet").index.max()

        # the next sync appends to the same folder, an hour after the last sample
        w = RecordingWriter(folder, "Movesense test", fs)
        w.write(_hours_of_samples(start + pd.Timedelta(hours=3), 1.0, fs))
        w.close()
        row = c.get("/api/me/recordings").json()["recordings"][0]
        assert (row["imported"], row["update"]) == (True, True)
        assert row["until"].startswith("2026-10-04T11:59")  # last sample, local time

        assert _wait(c, c.post("/api/me/import", json={"name": "week"}).json())["state"] == "done"
        row = c.get("/api/me/recordings").json()["recordings"][0]
        assert (row["imported"], row["update"]) == (True, False)
        assert ws2._concat("me", "minutes.parquet").index.max() > first_end  # the new hour is in
        bouts = ws2._concat_bouts("me")
        assert not bouts.duplicated(subset=["start", "end"]).any()  # old walks not counted twice
        assert len(ws2._uploads("me")) == 2  # two imports of one folder, one person


def test_new_activity_types_follow_their_rules(authed: TestClient) -> None:
    day = "2026-01-06"  # the synthetic day: a 10 min walk at the top of every hour from 08 to 20

    def get() -> dict:
        return authed.get(f"/api/me/day/{day}").json()

    def log(start: str, minutes: float, kind: str) -> dict:
        r = authed.post(
            "/api/me/workouts",
            json={"date": day, "start": start, "duration_min": minutes, "type": kind},
        )
        assert r.status_code == 200, r.text
        return r.json()

    types = authed.get("/api/me/workout-types").json()
    for kind in ("stairs", "cooking", "brushing teeth", "commute", "running"):
        assert kind in types["types"] and types["default_min"][kind] > 0
    base = get()
    base_steps, base_sitting = base["metrics"]["steps"], base["sitting"]["sitting_min"]
    made = []

    # brushing teeth looks like walking to a step counter: its steps are left out
    made.append(log("08:00", 10, "brushing teeth"))
    teeth = get()
    assert teeth["steps_removed"] > 0 and teeth["metrics"]["steps"] < base_steps

    # stairs are real steps and moderate effort: steps stay, minutes count as brisk
    made.append(log("09:00", 10, "stairs"))
    stairs = get()
    assert stairs["metrics"]["steps"] == teeth["metrics"]["steps"]
    assert stairs["sitting"]["workout_min"] == 10

    # cooking is standing and moving: not a sitting stretch, light, steps kept
    made.append(log("12:00", 120, "cooking"))
    cooking = get()
    assert cooking["sitting"]["sitting_min"] < stairs["sitting"]["sitting_min"]
    assert cooking["metrics"]["steps"] == stairs["metrics"]["steps"]
    assert cooking["sitting"]["workout_min"] == 10

    # a car or train ride is sitting, and the vehicle's vibration is not stepping
    made.append(log("16:00", 60, "commute"))
    ride = get()
    assert ride["sitting"]["sitting_min"] == cooking["sitting"]["sitting_min"]
    assert ride["steps_removed"] > teeth["steps_removed"]
    assert ride["metrics"]["steps"] < cooking["metrics"]["steps"]

    for w in made:
        assert authed.delete(f"/api/me/workouts/{w['id']}").json()["ok"]
    after = get()
    assert (
        after["metrics"]["steps"] == base_steps and after["sitting"]["sitting_min"] == base_sitting
    )


def test_weekly_diary_persists_separately_from_daily(ws: Workspace) -> None:
    date = "2026-10-22"
    with TestClient(create_movemore_app(ws, KEY), client=("127.0.0.1", 50000)) as c:
        daily_before = c.get("/api/me/diary").json()
        assert c.put("/api/me/diary", json={"date": date, "text": "Daily note"}).status_code == 200
        saved = c.put(
            "/api/me/diary", json={"scope": "week", "date": date, "text": "  Rest this week  "}
        )
        assert saved.json() == {"date": "2026-10-19", "text": "Rest this week"}
        assert c.get("/api/me/diary", params={"date": date}).json()["text"] == "Daily note"
    # A fresh app reads the week note from disk, using any date within that week.
    with TestClient(create_movemore_app(ws, KEY), client=("127.0.0.1", 50000)) as c:
        assert (
            c.get("/api/me/diary", params={"scope": "week", "date": "2026-10-25"}).json()
            == saved.json()
        )
        assert "2026-10-19" in c.get("/api/me/diary?scope=week").json()["entries"]
        assert c.get("/api/me/diary?scope=week&date=2026-10-26").json()["text"] == ""
        assert (
            c.put("/api/me/diary", json={"scope": "week", "date": date, "text": ""}).json()["text"]
            == ""
        )
        assert c.get("/api/me/diary", params={"date": date}).json()["text"] == "Daily note"
        assert (
            c.put(
                "/api/me/diary", json={"scope": "week", "date": "2026-02-30", "text": "x"}
            ).status_code
            == 400
        )
        assert c.get("/api/me/diary?scope=year").status_code == 422
        c.put("/api/me/diary", json={"date": date, "text": daily_before["entries"].get(date, "")})


def test_other_activity_needs_a_name(authed: TestClient) -> None:
    base = {"date": "2026-01-07", "start": "09:00", "duration_min": 30, "type": "other"}
    assert authed.post("/api/me/workouts", json=base).status_code == 400
    made = authed.post("/api/me/workouts", json={**base, "label": "  rowing   machine "}).json()
    assert made["label"] == "rowing machine" and made["intensity"] == "moderate"
    ride = {**base, "type": "cycling", "label": "ignored"}
    assert "label" not in authed.post("/api/me/workouts", json=ride).json()
    assert authed.get("/api/me/workout-types").json()["recent_labels"] == ["rowing machine"]
    for w in authed.get("/api/me/day/2026-01-07").json()["workouts"]:
        authed.delete(f"/api/me/workouts/{w['id']}")
