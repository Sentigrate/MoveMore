"""Staff notes → tags, so a note can be lined up against a resident's sensor data."""

from __future__ import annotations

from typing import Any

from movemore.coach.llm import CoachLLM, CoachUnavailable

CARE_TAGS: dict[str, str] = {
    "fall": "a fall, found on the floor, a near fall",
    "pain": "pain, sore, stiff, an injury",
    "unwell": "unwell, poorly, a cold, feverish",
    "suspected_infection": "signs of an infection: fever, coughing, burning when passing urine",
    "confusion": "more confused or disoriented than usual",
    "agitation": "restless, agitated, wandering, anxious",
    "poor_sleep": "a bad night, awake a lot, up at night",
    "low_appetite": "ate little, skipped meals",
    "low_fluids": "drank little",
    "refused_activity": "didn't want to walk, join activities or get up",
    "physio_session": "physio or exercise session",
    "visit": "visitors, family, an outing",
    "hospital": "a hospital visit or stay, an emergency",
    "medication_change": "new, stopped or changed medication",
    "room_change": "moved room or ward",
    "sensor_issue": "band not worn, removed, itching, charging",
}

SYSTEM = """You tag short notes written by care-home staff about one resident.

Pick only tags that the note clearly supports; an empty list is fine. Notes may be in English or
Dutch and use care shorthand. Do not guess beyond the text.

Tags:
""" + "\n".join(f"- {k}: {v}" for k, v in CARE_TAGS.items())

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tags": {"type": "array", "items": {"type": "string", "enum": list(CARE_TAGS)}},
    },
    "required": ["tags"],
    "additionalProperties": False,
}


def clean_care_tags(tags: Any) -> list[str]:
    wanted = set(tags or [])
    return [t for t in CARE_TAGS if t in wanted]


def tag_care_note(llm: CoachLLM, text: str) -> list[str]:
    try:
        return clean_care_tags(llm.json("tags", SYSTEM, text, SCHEMA).get("tags"))
    except (CoachUnavailable, ValueError, TypeError, AttributeError) as exc:
        raise CoachUnavailable(str(exc)) from exc
