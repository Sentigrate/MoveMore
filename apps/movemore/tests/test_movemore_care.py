"""Care mode: staff notes and their triage rule, care-plan goals, shift handover (fake model)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("fastapi")
from distrimuse_imu_mobility.config import load_config
from distrimuse_imu_mobility.testing import T0, make_recording, synthetic_days
from fastapi.testclient import TestClient
from test_movemore_coach import FakeLLM

from movemore.care_plan import clean_plan, progress, suggest
from movemore.care_rules import note_reasons
from movemore.coach.llm import CoachUnavailable
from movemore.coach.ward import ward_facts, write_handover
from movemore.movemore import create_movemore_app
from movemore.summaries import Workspace

LAST = (T0 + pd.Timedelta(days=2)).normalize()  # the synthetic recording covers 3 days
DAY = str(LAST.date())


@pytest.fixture(scope="module")
def ws(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    ws = Workspace(tmp_path_factory.mktemp("ws"), load_config())
    for name, seed in (("Ann Peeters", 4), ("Bob Janssens", 5)):
        rec = make_recording(synthetic_days(3, 20.0, np.random.default_rng(seed)), 20.0)
        ws.import_recording(rec, name)
    return ws


@pytest.fixture
def ids(ws: Workspace) -> dict[str, str]:
    return {r["name"]: r["id"] for r in ws.residents()}


@pytest.fixture
def fake() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(ws: Workspace, fake: FakeLLM, ids: dict[str, str]) -> Iterator[TestClient]:
    (ws.root / "movemore.json").unlink(missing_ok=True)
    for rid in ids.values():
        (ws.root / rid / "care_notes.json").unlink(missing_ok=True)
        (ws.root / rid / "care_plan.json").unlink(missing_ok=True)
    with TestClient(create_movemore_app(ws, "k", coach_llm=fake), client=("127.0.0.1", 50000)) as c:
        yield c


def test_note_rules_need_recent_matching_text_or_staff_tags() -> None:
    as_of = pd.Timestamp("2026-10-15")
    notes = [
        {"date": "2026-10-14", "text": "Found on the floor, had a fall in the bathroom"},
        {"date": "2026-10-10", "text": "Fell over last week"},  # too old
        {"date": "2026-10-15", "text": "Back from hospital this afternoon"},
        {"date": "2026-10-15", "text": "fell asleep early", "tags": ["fall"], "tag_source": "ai"},
    ]
    reasons = note_reasons(notes, as_of)
    assert reasons == [
        ("attention", "a fall noted on Wed 14 Oct (staff note)"),
        ("watch", "hospital mentioned on Thu 15 Oct (staff note)"),
    ]
    staff_tagged = [
        {"date": "2026-10-15", "text": "see chart", "tags": ["fall"], "tag_source": "you"}
    ]
    assert note_reasons(staff_tagged, as_of)[0][0] == "attention"


def test_a_fall_note_raises_triage_with_ai_off(client: TestClient, ids: dict[str, str]) -> None:
    rid = ids["Ann Peeters"]
    before = {r["id"]: r for r in client.get("/api/care/overview").json()["residents"]}
    assert not any("staff note" in t for t in before[rid]["reasons"])
    r = client.post(
        f"/api/care/residents/{rid}/notes", json={"date": DAY, "text": "Fell over at breakfast"}
    )
    assert r.status_code == 200 and r.json()["tags"] == []  # AI off: no tags suggested
    after = {r["id"]: r for r in client.get("/api/care/overview").json()["residents"]}
    assert after[rid]["level"] == "attention"
    assert after[rid]["reasons"][0].startswith("a fall noted on")
    assert after[rid]["latest_note"]["text"] == "Fell over at breakfast"


def test_note_crud_and_tags(client: TestClient, fake: FakeLLM, ids: dict[str, str]) -> None:
    rid = ids["Bob Janssens"]
    client.put("/api/me/coach", json={"care_enabled": True})
    fake.answers["tags"] = [{"tags": ["low_appetite", "made_up"]}]
    note = client.post(
        f"/api/care/residents/{rid}/notes",
        json={"date": DAY, "time": "08:30", "text": "Ate little", "author": "KD"},
    ).json()
    assert note["tags"] == ["low_appetite"] and note["tag_source"] == "ai"
    fixed = client.put(
        f"/api/care/residents/{rid}/notes/{note['id']}/tags", json={"tags": ["low_fluids"]}
    )
    assert fixed.json()["tag_source"] == "you"
    bad = client.put(f"/api/care/residents/{rid}/notes/{note['id']}/tags", json={"tags": ["x"]})
    assert bad.status_code == 400
    assert (
        client.post(
            f"/api/care/residents/{rid}/notes", json={"date": "2026-13-01", "text": "x"}
        ).status_code
        == 400
    )
    assert (
        client.post("/api/care/residents/nobody/notes", json={"date": DAY, "text": "x"}).status_code
        == 404
    )
    # tagging fails: the note is still saved
    fake.answers["tags"] = [CoachUnavailable("offline")]
    kept = client.post(f"/api/care/residents/{rid}/notes", json={"date": DAY, "text": "Quiet day"})
    assert kept.status_code == 200 and kept.json()["tags"] == []
    assert len(client.get(f"/api/care/residents/{rid}/notes").json()["notes"]) == 2
    assert client.delete(f"/api/care/residents/{rid}/notes/{note['id']}").json() == {"ok": True}
    assert client.delete(f"/api/care/residents/{rid}/notes/{note['id']}").status_code == 404


def test_care_plan_suggestions_and_progress(
    ws: Workspace, client: TestClient, ids: dict[str, str]
) -> None:
    rid = ids["Ann Peeters"]
    s = suggest(ws, rid, LAST)
    usual = s["steps"]["usual"]
    assert usual and s["steps"]["suggested"] <= round(usual * 1.1, -2)
    assert s["walks"]["usual"] is not None
    plan = clean_plan({"steps_per_day": 1000, "walks_per_day": 1, "note": " short walks "})
    assert plan == {"steps_per_day": 1000, "walks_per_day": 1, "note": "short walks"}
    with pytest.raises(ValueError):
        clean_plan({"steps_per_day": 5})
    prog = progress(ws, rid, plan, LAST)
    assert (
        prog["steps_per_day"]["met"] == prog["steps_per_day"]["of"] > 0
    )  # synthetic days walk a lot

    r = client.put(f"/api/care/residents/{rid}/plan", json={"steps_per_day": 99999})
    assert r.status_code == 400
    got = client.put(
        f"/api/care/residents/{rid}/plan", json={"steps_per_day": 1000, "set_by": "physio"}
    ).json()
    assert got["plan"]["steps_per_day"] == 1000 and got["progress"]["steps_per_day"]["of"] > 0
    row = {r["id"]: r for r in client.get("/api/care/overview").json()["residents"]}[rid]
    assert row["plan_progress"]["steps_per_day"]["target"] == 1000


def handover_answer(aliases: list[str], text: str = "Less active this week.") -> dict:
    return {
        "headline": "One resident needs a look today",
        "residents": [
            {"alias": a, "summary": f"{a}: {text}", "checks": ["check_sensor", "nope"]}
            for a in aliases
        ],
        "data_issues": None,
    }


def test_ward_facts_use_aliases_not_names(ws: Workspace, ids: dict[str, str]) -> None:
    rows = [ws.care_summary(rid, LAST) for rid in ids.values()]
    rows[0]["level"], rows[0]["reasons"] = "attention", ["steps -50% vs their usual this week"]
    sheet = ward_facts(ws, rows, LAST)
    blob = json.dumps(sheet["facts"])
    assert "Ann" not in blob and "Bob" not in blob and "Peeters" not in blob
    assert sheet["facts"]["flagged"][0]["alias"] == "R01"
    assert sheet["aliases"]["R01"] == rows[0]["id"]


def test_handover_puts_names_back_and_keeps_triage_order(
    ws: Workspace, fake: FakeLLM, ids: dict[str, str]
) -> None:
    rows = [ws.care_summary(rid, LAST) for rid in ids.values()]
    for r in rows:
        r["level"], r["reasons"] = "watch", ["a slow decline over the past month"]
    rows[1]["level"] = "attention"
    sheet = ward_facts(ws, rows, LAST)
    names = {r["id"]: r["name"] for r in rows}
    fake.answers["review"] = [handover_answer(["R02", "R01"])]
    out = write_handover(fake, sheet, names)
    assert [r["level"] for r in out["residents"]] == ["attention", "watch"]
    first = out["residents"][0]
    assert first["name"] == rows[1]["name"] and first["summary"].startswith(rows[1]["name"])
    assert [c["id"] for c in first["checks"]] == ["check_sensor"]  # unknown ids dropped

    fake.answers["review"] = [handover_answer(["R01", "R02"], "walked 54,321 steps")] * 2
    with pytest.raises(CoachUnavailable):
        write_handover(fake, sheet, names)
    fake.answers["review"] = [handover_answer(["R01"])]  # skipping a resident is refused
    with pytest.raises(CoachUnavailable):
        write_handover(fake, sheet, names)


def test_handover_api(client: TestClient, fake: FakeLLM, ids: dict[str, str]) -> None:
    assert client.post("/api/care/handover").status_code == 409  # ward AI is off
    rid = ids["Ann Peeters"]
    client.post(
        f"/api/care/residents/{rid}/notes", json={"date": DAY, "text": "Had a fall in the corridor"}
    )
    client.put("/api/me/coach", json={"care_enabled": True})
    facts = client.get("/api/care/handover/facts").json()
    assert "Ann" not in json.dumps(facts)
    aliases = [r["alias"] for r in facts["flagged"]]
    fake.answers["review"] = [handover_answer(aliases)]
    made = client.post("/api/care/handover").json()["handover"]
    assert made["residents"][0]["name"] == "Ann Peeters"
    assert client.get("/api/care/handover").json()["fresh"] is True
    fake.answers["tags"] = [{"tags": []}]
    client.post(
        f"/api/care/residents/{rid}/notes", json={"date": DAY, "text": "Walked to the garden"}
    )
    assert client.get("/api/care/handover").json()["fresh"] is False
    assert client.get("/api/me/coach").json()["care_enabled"] is True
    assert client.get("/api/me/coach").json()["enabled"] is False  # the personal coach is separate
