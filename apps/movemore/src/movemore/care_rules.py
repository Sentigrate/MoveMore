"""Fixed, readable rules that let a staff note change a resident's triage level.

Only these rules do that: the language model never sets a level. A note counts when its text
matches (``coach.safety.RED_FLAGS``, or a hospital stay) or when staff themselves tagged it.
Tags suggested by the model alone don't count.
"""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from movemore.coach.safety import RED_FLAGS

#: How long a note keeps raising the level: today and the two days before.
NOTE_DAYS = 3
HOSPITAL = re.compile(
    r"\b(hospital|admitted|a&e|emergency department|ziekenhuis|opgenomen|spoed)\b", re.I
)
#: Staff-confirmed tags that count like the matching phrase.
TAG_FLAGS = {"fall": "a fall", "hospital": "hospital"}
DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def note_reasons(notes: list[dict[str, Any]], as_of: pd.Timestamp) -> list[tuple[str, str]]:
    """``(level, text)`` reasons from staff notes since ``NOTE_DAYS`` days before ``as_of``."""
    first = (as_of - pd.Timedelta(days=NOTE_DAYS - 1)).normalize()
    found: dict[str, str] = {}  # flag -> date of its latest note
    for note in sorted(notes, key=lambda n: (n["date"], n.get("time", ""))):
        day = pd.Timestamp(note["date"])
        if day < first:  # notes written after the last sync count too
            continue
        text = note.get("text", "")
        flags = {name for name, pattern in RED_FLAGS.items() if pattern.search(text)}
        if HOSPITAL.search(text):
            flags.add("hospital")
        if note.get("tag_source") == "you":
            flags |= {TAG_FLAGS[t] for t in note.get("tags", []) if t in TAG_FLAGS}
        for flag in flags:
            found[flag] = note["date"]

    reasons: list[tuple[str, str]] = []
    for flag, date in found.items():
        d = pd.Timestamp(date)
        when = f"{DOW[d.weekday()]} {d.day} {d.strftime('%b')}"
        if flag == "hospital":
            reasons.append(("watch", f"hospital mentioned on {when} (staff note)"))
        else:
            reasons.append(("attention", f"{flag} noted on {when} (staff note)"))
    return sorted(reasons, key=lambda r: r[0] != "attention")
