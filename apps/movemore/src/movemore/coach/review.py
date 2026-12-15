"""The weekly coach review: the fact sheet in, a short grounded story and one next step out."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from movemore.coach.llm import MODELS, CoachLLM, CoachUnavailable, facts_hash
from movemore.coach.safety import (
    SAFETY_NEXT_STEP,
    red_flags,
    unsupported_numbers,
)

#: Bump when the prompt or schema changes, so cached reviews are rewritten.
PROMPT_VERSION = "review-2"

#: The same evidence as the Learn tab (learn.js, numbers checked against the sources).
EVIDENCE = [
    "Steps: in 15 studies of 47,471 adults, more steps went with longer life; over 60 the benefit "
    "levelled off around 6,000 to 8,000 a day (Paluch 2022).",
    "Brisk minutes: the WHO advises 150 to 300 moderate minutes a week, or 75 to 150 vigorous "
    "(WHO 2020). MoveMore counts brisk movement lasting 5 minutes or more plus logged activities; "
    "a vigorous minute counts double.",
    "Strength: the WHO advises muscle-strengthening on 2 or more days a week; a wrist sensor can't "
    "see it, so only logged sessions count.",
    "Sitting: long unbroken stretches are the problem; a few minutes of light walking every 20 to "
    "30 minutes lowered the rise in blood sugar after meals in lab studies (Dunstan 2012, Duran "
    "2023).",
    "Bedtime: regular sleepers tended to live longer, and regularity mattered more than sleep "
    "length (Windred 2024, UK Biobank).",
]

SYSTEM = """You are the coach in MoveMore, a personal app that turns a wrist movement sensor, \
hand-logged activities and a personal diary into a weekly review. Write the review of one week \
for the person themself, from the JSON fact sheet you are given.

How to write it:
- Warm, plain, encouraging British English; address the person as "you". No jargon, no emoji, \
no exclamation marks, no blame.
- Connect the numbers to what the person wrote and logged: the diary, the weekly note, the \
activities, the weekend before the week. Their explanations are their own interpretation: say \
"you noted…", and never claim the sensor shows a cause.
- Use only numbers that appear in the fact sheet or the evidence below, and quote them as given \
(rounding is fine). Never compute new numbers such as differences, percentages or averages; the \
fact sheet already has the ones you may use.
- Respect data sufficiency. If `data_sufficiency.sufficient` is false, say plainly that there are \
too few fully worn days to compare this week with others, and describe single days instead of \
trends. A tag pattern with `sufficient: false` may be mentioned only as "too few days to tell". \
Days without sensor data are unknown, not inactive.
- If the week is in progress, say "so far" and don't judge days that haven't happened.
- Never diagnose, never comment on medication, and never suggest targets beyond the person's \
own goals. If the person is ill, injured or recovering, the next step is rest and an easy, \
gradual restart once they feel well.
- The next step is one small, concrete, realistic action for the coming days that fits the \
notes and the goals (what, when, how long). One sentence or two.

Shape: the app already shows the numbers in charts and tiles right above your text, so don't \
repeat them all; say what they mean. A headline of at most 8 words. Then 2 to 4 sections, each \
exactly one sentence of at most 25 words, titled from: "Movement" (how active the week was), \
"Sleep" (how the nights went), "Your notes" (what the diary and activities add), "Context", \
"Mobility index". The next step is one sentence. Put a short data caveat in `caveat` when data \
is thin, otherwise null.

Evidence behind the goals (you may cite it briefly when it helps):
""" + "\n".join(f"- {e}" for e in EVIDENCE)

SECTION_TITLES = ["Movement", "Sleep", "Your notes", "Context", "Mobility index"]

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "enum": SECTION_TITLES},
                    "text": {"type": "string"},
                },
                "required": ["title", "text"],
                "additionalProperties": False,
            },
        },
        "next_step": {"type": "string"},
        "caveat": {"type": ["string", "null"]},
    },
    "required": ["headline", "sections", "next_step", "caveat"],
    "additionalProperties": False,
}


def _all_text(review: dict[str, Any]) -> str:
    parts = [review["headline"], review["next_step"], review.get("caveat") or ""]
    parts += [s["text"] for s in review["sections"]]
    return "\n".join(parts)


def _check_shape(raw: dict[str, Any]) -> dict[str, Any]:
    try:
        sections = [
            {"title": str(s["title"]), "text": str(s["text"]).strip()}
            for s in raw["sections"]
            if s.get("title") in SECTION_TITLES and str(s.get("text", "")).strip()
        ][:4]
        review = {
            "headline": str(raw["headline"]).strip(),
            "sections": sections,
            "next_step": str(raw["next_step"]).strip(),
            "caveat": (str(raw["caveat"]).strip() or None) if raw.get("caveat") else None,
        }
    except (KeyError, TypeError, AttributeError) as exc:
        raise CoachUnavailable("the review had an unexpected shape") from exc
    if not review["headline"] or not sections or not review["next_step"]:
        raise CoachUnavailable("the review was incomplete")
    return review


def diary_texts(facts: dict[str, Any]) -> list[str]:
    days = facts["days"] + facts.get("weekend_before_this_week", [])
    texts = [d.get("diary", "") for d in days]
    texts += [a.get("note", "") for d in days for a in d.get("activities", [])]
    return [*texts, facts.get("weekly_note") or ""]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _story_lines(review: dict[str, Any]) -> list[str]:
    """The week's own story: headline, sections and next step (the data caveat may repeat)."""
    lines = [review.get("headline", ""), review.get("next_step", "")]
    lines += [sec.get("text", "") for sec in review.get("sections", [])]
    return [t for t in lines if len(_norm(t).split()) >= 5]  # short stock phrases may repeat


def repeated_lines(review: dict[str, Any], others: list[dict[str, Any]]) -> list[str]:
    """Story lines that another week's review already used, word for word."""
    seen = {_norm(t) for o in others for t in _story_lines(o)}
    return [t for t in _story_lines(review) if _norm(t) in seen]


def write_review(
    llm: CoachLLM, facts: dict[str, Any], others: list[dict[str, Any]] | tuple[()] = ()
) -> dict[str, Any]:
    """Ask for a review, one retry; reject numbers the facts don't back and text that repeats
    a neighbouring week's review (``others``), so each week reads as its own."""
    user = json.dumps(facts, ensure_ascii=False, indent=1)
    allowed = {"facts": facts, "evidence": EVIDENCE}
    prompt = user
    for _attempt in range(2):
        review = _check_shape(llm.json("review", SYSTEM, prompt, SCHEMA))
        bad = unsupported_numbers(_all_text(review), allowed)
        repeats = repeated_lines(review, list(others))
        if not bad and not repeats:
            break
        problems = []
        if bad:
            listed = ", ".join(f"{b:g}" for b in bad)
            problems.append(
                f"it quoted numbers that are not in this fact sheet ({listed}); use only numbers"
                " that appear in the fact sheet"
            )
        if repeats:
            problems.append(
                "it repeated sentences from another week's review word for word; describe this"
                " week ("
                + facts["week"]["start"]
                + " to "
                + facts["week"]["end"]
                + ") in its own words"
            )
        prompt = f"{user}\n\nA previous draft was rejected: {'; and '.join(problems)}."
    else:
        raise CoachUnavailable(
            "the review quoted numbers the data doesn't support"
            if bad
            else "the review repeated another week's text"
        )

    flags = red_flags(diary_texts(facts))
    if flags:
        review["next_step"] = SAFETY_NEXT_STEP.format(what=" and ".join(flags))
    used_notes = sum(bool(d.get("diary")) for d in facts["days"]) + bool(facts.get("weekly_note"))
    return {
        **review,
        "safety_flags": flags,
        "based_on": {
            "fully_worn_days": facts["data_sufficiency"]["fully_worn_days"],
            "nights": facts["this_week"]["nights_with_sleep"],
            "diary_notes": used_notes,
            "activities": sum(len(d.get("activities", [])) for d in facts["days"]),
            "sufficient": facts["data_sufficiency"]["sufficient"],
        },
        "model": MODELS["review"],
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "facts_hash": facts_hash(facts, PROMPT_VERSION),
    }
