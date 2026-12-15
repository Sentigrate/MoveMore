"""Guards around the model: red flags in the diary, and numbers that the fact sheet doesn't back."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

#: Diary phrases after which MoveMore gives no activity advice and points to a doctor instead.
#: English and Dutch; "fell asleep" and "fall" (autumn) must not match.
RED_FLAGS: dict[str, re.Pattern[str]] = {
    "a fall": re.compile(
        r"\b(fell (over|down|off)|had a fall|took a fall|fallen (over|down)|gevallen|"
        r"ben gevallen|valpartij)\b",
        re.I,
    ),
    "chest pain": re.compile(r"\b(chest (pain|tightness)|pijn (in|op) de borst|borstpijn)\b", re.I),
    "shortness of breath": re.compile(
        r"\b(short(ness)? of breath|breathless|can'?t breathe|kortademig|ademnood)\b", re.I
    ),
    "fainting": re.compile(
        r"\b(faint(ed|ing)?|passed out|blacked out|flauwgevallen|bewustzijn verloren)\b", re.I
    ),
    "dizziness": re.compile(r"\b(dizz(y|iness)|duizelig)\b", re.I),
    "sudden weakness or numbness": re.compile(
        r"\b(sudden(ly)? (weak|numb|confus)\w*|slurred|verlamd|gevoelloos)\b", re.I
    ),
}

SAFETY_NEXT_STEP = (
    "You mentioned {what}. MoveMore can't judge that, so it gives no activity advice this week. "
    "If it is new, keeps happening or worries you, contact your GP. For chest pain, sudden "
    "weakness or trouble breathing, call 112."
)


def red_flags(texts: Iterable[str]) -> list[str]:
    found: list[str] = []
    for text in texts:
        for name, pattern in RED_FLAGS.items():
            if name not in found and pattern.search(text or ""):
                found.append(name)
    return found


_NUMBER = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])\d+(?:\.\d+)?")
#: Small counts ("2 days", "3 nights") are always fine to say.
_FREE = set(range(0, 11))


def numbers_in(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in _NUMBER.findall(text)]


def _walk(value: Any) -> Iterable[float]:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int | float):
        yield float(value)
    elif isinstance(value, str):
        yield from numbers_in(value.replace("-", " ").replace(":", " "))
    elif isinstance(value, dict):
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _walk(v)


def unsupported_numbers(text: str, facts: dict[str, Any]) -> list[float]:
    """Numbers in ``text`` that match no fact-sheet value (1 % or ±0.05 slack for rounding)."""
    known = set(_walk(facts))
    bad: list[float] = []
    for x in numbers_in(text):
        if x in _FREE or x in known:
            continue
        if any(abs(x - v) <= max(0.051, 0.01 * abs(v)) for v in known):
            continue
        bad.append(x)
    return bad
