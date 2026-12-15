"""MoveMore Coach: fact sheet, number and safety guards, diary tags, review API (fake model)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi")
from distrimuse_imu_mobility.config import load_config
from distrimuse_imu_mobility.testing import T0, make_recording, synthetic_days
from fastapi.testclient import TestClient

from movemore.coach.facts import split_by_tag, week_facts
from movemore.coach.llm import CoachUnavailable, Task
from movemore.coach.review import write_review
from movemore.coach.safety import red_flags, unsupported_numbers
from movemore.movemore import create_movemore_app
from movemore.schemas import GOALS
from movemore.summaries import Workspace

GOAL_VALUES = {k: v["default"] for k, v in GOALS.items()}
WEEK = str(T0.date())  # the synthetic recording starts on a Monday


class FakeLLM:
    """Answers from a queue per task and records what it was sent."""

    def __init__(self) -> None:
        self.answers: dict[str, list[Any]] = {"review": [], "tags": []}
        self.calls: list[tuple[str, str]] = []

    def json(self, task: Task, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((task, user))
        answer = self.answers[task].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)


def review_answer(headline: str = "A steady start", text: str = "You moved on 3 days.") -> dict:
    return {
        "headline": headline,
        "sections": [{"title": "Movement", "text": text}],
        "next_step": "Take a short walk after lunch on two days.",
        "caveat": None,
    }


@pytest.fixture(scope="module")
def ws(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    ws = Workspace(tmp_path_factory.mktemp("ws"), load_config())
    rec = make_recording(synthetic_days(3, 20.0, np.random.default_rng(4)), 20.0, subject="me")
    ws.import_recording(rec, "Me")
    return ws


@pytest.fixture
def fake() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(ws: Workspace, fake: FakeLLM) -> Iterator[TestClient]:
    (ws.root / "movemore.json").unlink(missing_ok=True)
    with TestClient(create_movemore_app(ws, "k", coach_llm=fake), client=("127.0.0.1", 50000)) as c:
        yield c


def test_week_facts_reports_thin_data(ws: Workspace) -> None:
    f = week_facts(ws, "me", WEEK, GOAL_VALUES, {}, {}, {}, today=WEEK)
    assert f["week"]["start"] == WEEK and len(f["days"]) == 7
    assert f["data_sufficiency"]["fully_worn_days"] <= 3
    assert f["data_sufficiency"]["sufficient"] is False  # 3 synthetic days is too few to compare
    assert f["week"]["in_progress"] is True
    worn = [d for d in f["days"] if d["sensor_data"]]
    assert worn and all("goals_met" in d for d in worn)
    assert not any(d["sensor_data"] for d in f["days"][4:])
    json.dumps(f, allow_nan=False)


def test_split_by_tag_needs_enough_days() -> None:
    rows = [
        {"date": f"2026-01-0{i}", "has_data": True, "valid_day": True, "steps": s, "workouts": []}
        for i, s in enumerate([4000, 5000, 8000, 9000, 10000, 7000], start=1)
    ]
    tags = {"2026-01-01": {"tags": ["unwell"]}, "2026-01-02": {"tags": ["unwell"]}}
    out = split_by_tag(rows, "steps", "unwell", tags)
    assert out["n_with"] == 2 and out["n_without"] == 4 and out["sufficient"] is False
    assert out["mean_with"] == 4500 and out["difference"] == 4500 - 8500
    tags["2026-01-03"] = {"tags": ["unwell"]}
    assert split_by_tag(rows, "steps", "unwell", tags)["sufficient"] is True
    with pytest.raises(ValueError):
        split_by_tag(rows, "heart_rate", "unwell", tags)


def test_number_guard_and_red_flags() -> None:
    facts = {"steps": 7421, "sleep": 7.2, "note": "rested 22–23 October"}
    assert unsupported_numbers("About 7,400 steps and 7.2 h; rest on 22 October.", facts) == []
    assert unsupported_numbers("You walked 12,000 steps", facts) == [12000.0]
    assert unsupported_numbers("on 3 days", facts) == []  # small counts are free
    assert red_flags(["I fell asleep early", "lovely fall colours"]) == []
    assert red_flags(["I fell over on the stairs", "a bit dizzy"]) == ["a fall", "dizziness"]
    assert red_flags(["Ik ben gisteren gevallen"]) == ["a fall"]


def test_review_retries_once_then_gives_up(ws: Workspace, fake: FakeLLM) -> None:
    f = week_facts(ws, "me", WEEK, GOAL_VALUES, {}, {}, {}, today=WEEK)
    fake.answers["review"] = [review_answer(text="You walked 98,765 steps."), review_answer()]
    out = write_review(fake, f)
    assert out["headline"] == "A steady start" and len(fake.calls) == 2
    assert "98765" in fake.calls[1][1]  # the retry names the unsupported number
    assert out["based_on"]["sufficient"] is False and out["safety_flags"] == []

    fake.answers["review"] = [review_answer(text="98,765 steps")] * 2
    with pytest.raises(CoachUnavailable):
        write_review(fake, f)


def test_red_flag_replaces_the_next_step(ws: Workspace, fake: FakeLLM) -> None:
    diary = {WEEK: "Had a fall in the bathroom this morning."}
    f = week_facts(ws, "me", WEEK, GOAL_VALUES, diary, {}, {}, today=WEEK)
    fake.answers["review"] = [review_answer()]
    out = write_review(fake, f)
    assert out["safety_flags"] == ["a fall"] and "GP" in out["next_step"]


def test_coach_is_off_by_default(client: TestClient, fake: FakeLLM) -> None:
    assert client.get("/api/me/coach").json()["enabled"] is False
    assert client.post("/api/me/coach/review", params={"week": WEEK}).status_code == 409
    r = client.put("/api/me/diary", json={"date": WEEK, "text": "Felt tired"})
    assert r.json()["tags"] is None and fake.calls == []  # nothing is sent while it is off


def test_review_api_caches_until_the_data_changes(client: TestClient, fake: FakeLLM) -> None:
    client.put("/api/me/coach", json={"enabled": True})
    assert client.get("/api/me/coach/review", params={"week": WEEK}).json()["review"] is None
    fake.answers["review"] = [review_answer()]
    made = client.post("/api/me/coach/review", params={"week": "2026-01-07"})  # any day of it
    assert made.status_code == 200 and made.json()["review"]["headline"] == "A steady start"
    got = client.get("/api/me/coach/review", params={"week": WEEK}).json()
    assert got["fresh"] is True and got["review"]["facts_hash"]

    fake.answers["tags"] = [{"tags": ["tired"], "mood": None, "energy": 2}]
    client.put("/api/me/diary", json={"date": WEEK, "text": "Very tired today"})
    assert client.get("/api/me/coach/review", params={"week": WEEK}).json()["fresh"] is False
    facts = client.get("/api/me/coach/facts", params={"week": WEEK}).json()
    assert facts["days"][0]["diary"] == "Very tired today"
    assert facts["days"][0]["diary_tags"] == {"tags": ["tired"], "energy": 2}

    fake.answers["review"] = [CoachUnavailable("offline")]
    r = client.post("/api/me/coach/review", params={"week": WEEK})
    assert r.status_code == 503 and "offline" in r.json()["detail"]
    assert client.get("/api/me/coach/review", params={"week": "nope"}).status_code == 400


def test_diary_tags_from_model_and_from_you(client: TestClient, fake: FakeLLM) -> None:
    client.put("/api/me/coach", json={"enabled": True})
    fake.answers["tags"] = [{"tags": ["unwell", "made_up"], "mood": 9, "energy": 2}]
    r = client.put("/api/me/diary", json={"date": WEEK, "text": "A cold, stayed in"}).json()
    assert r["tags"] == {"tags": ["unwell"], "mood": None, "energy": 2, "source": "ai"}
    # saving the same text again does not call the model
    client.put("/api/me/diary", json={"date": WEEK, "text": "A cold, stayed in"})
    assert len([c for c in fake.calls if c[0] == "tags"]) == 1

    mine = {"date": WEEK, "tags": ["unwell", "home_day"], "mood": 2}
    assert client.put("/api/me/diary/tags", json=mine).json()["tags"]["source"] == "you"
    got = client.get("/api/me/diary", params={"date": WEEK}).json()
    assert got["tags"]["tags"] == ["unwell", "home_day"] and got["tags"]["mood"] == 2
    bad = {"date": WEEK, "tags": ["nope"]}
    assert client.put("/api/me/diary/tags", json=bad).status_code == 400

    # a failing model still saves the note
    fake.answers["tags"] = [CoachUnavailable("offline")]
    r = client.put("/api/me/diary", json={"date": WEEK, "text": "Better today"})
    assert r.status_code == 200 and r.json()["text"] == "Better today"
    # clearing the note clears its tags
    assert client.put("/api/me/diary", json={"date": WEEK, "text": ""}).json()["tags"] is None
    assert WEEK not in client.get("/api/me/diary").json()["tags"]


def test_claude_llm_reports_missing_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("anthropic")
    from movemore.coach.llm import ClaudeLLM

    class NoKey:
        class messages:  # mimics the SDK namespaces
            @staticmethod
            def create(**_: Any) -> Any:
                raise TypeError(
                    '"Could not resolve authentication method. Expected one of api_key"'
                )

        beta = type("Beta", (), {"messages": messages})

    with pytest.raises(CoachUnavailable, match="ANTHROPIC_API_KEY"):
        ClaudeLLM(client=NoKey()).json("tags", "s", "u", {})
    with pytest.raises(CoachUnavailable, match="ANTHROPIC_API_KEY"):
        ClaudeLLM(client=NoKey()).json("review", "s", "u", {})


def test_review_does_not_reuse_another_weeks_text(ws: Workspace, fake: FakeLLM) -> None:
    f = week_facts(ws, "me", WEEK, GOAL_VALUES, {}, {}, {}, today=WEEK)
    last_week = review_answer(headline="A quieter week", text="Tuesday's run carried the week.")
    fresh = review_answer(headline="Three busy days", text="You moved on 3 days.")
    fresh["next_step"] = "Walk to the shop on Thursday."
    fake.answers["review"] = [dict(last_week), fresh]
    out = write_review(fake, f, [last_week])
    assert out["headline"] == "Three busy days" and len(fake.calls) == 2
    assert "repeated sentences from another week" in fake.calls[1][1]

    fake.answers["review"] = [dict(last_week), dict(last_week)]
    with pytest.raises(CoachUnavailable, match="another week"):
        write_review(fake, f, [last_week])


def test_a_shared_data_caveat_is_not_a_repeat() -> None:
    from movemore.coach.review import repeated_lines

    a = {**review_answer(), "caveat": "Too few fully worn days to compare with other weeks."}
    b = {
        **review_answer(
            headline="Busy start", text="Monday and Tuesday were your most active days."
        ),
        "next_step": "Walk to the market on Saturday morning.",
        "caveat": a["caveat"],
    }
    assert repeated_lines(b, [a]) == []
    assert repeated_lines(a, [a]) != []
