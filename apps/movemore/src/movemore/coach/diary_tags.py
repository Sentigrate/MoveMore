"""Diary notes → a few structured tags, so they can be lined up against the sensor data."""

from __future__ import annotations

from typing import Any

from movemore.coach.llm import CoachLLM, CoachUnavailable

#: Tags a note can get. Keep these short: they are chips in the app and keys in tag patterns.
DIARY_TAGS: dict[str, str] = {
    "unwell": "ill, a cold, flu, infection, feeling sick",
    "pain": "pain, an injury, sore or stiff body parts",
    "stress": "stress, worry, pressure, a hard day emotionally",
    "tired": "tired, low energy, fatigue",
    "poor_sleep": "slept badly, woke up a lot, short night",
    "good_sleep": "slept well, rested",
    "busy_work": "a long or busy work day",
    "home_day": "worked from home or stayed in",
    "travel": "a trip, travelling, away from home",
    "social": "visits, a party, time with friends or family",
    "alcohol": "drinking alcohol",
    "bad_weather": "rain, cold, storm keeping you in",
    "rest_day": "a deliberate rest or recovery day",
}

SYSTEM = """You tag short personal diary notes from a movement and sleep app.

Pick only tags that the note clearly supports; an empty list is fine. Rate mood and energy from 1
(very low) to 5 (very good) only when the note expresses them, otherwise null. Notes may be in
English or Dutch. Do not guess beyond the text.

Tags:
""" + "\n".join(f"- {k}: {v}" for k, v in DIARY_TAGS.items())

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tags": {"type": "array", "items": {"type": "string", "enum": list(DIARY_TAGS)}},
        "mood": {"type": ["integer", "null"]},
        "energy": {"type": ["integer", "null"]},
    },
    "required": ["tags", "mood", "energy"],
    "additionalProperties": False,
}


def clean_tags(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep known tags (in a fixed order) and 1-5 ratings; drop anything else."""
    wanted = set(raw.get("tags") or [])

    def rating(v: Any) -> int | None:
        return int(v) if isinstance(v, int | float) and 1 <= v <= 5 else None

    return {
        "tags": [t for t in DIARY_TAGS if t in wanted],
        "mood": rating(raw.get("mood")),
        "energy": rating(raw.get("energy")),
    }


def tag_note(llm: CoachLLM, text: str) -> dict[str, Any]:
    try:
        return clean_tags(llm.json("tags", SYSTEM, text, SCHEMA))
    except (CoachUnavailable, ValueError, TypeError) as exc:
        raise CoachUnavailable(str(exc)) from exc
