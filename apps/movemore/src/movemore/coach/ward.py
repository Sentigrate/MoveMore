"""The shift handover: the ward's triage, notes and care-plan progress in; a short briefing out.

The triage rules (``Workspace.care_summary``) decide who is listed, in which order and at which
level. The model only words a summary per resident and picks "things to check" from a fixed
list. It sees pseudonyms (R01, R02, …), never names; the server puts the names back.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pandas as pd

from movemore.care_plan import progress
from movemore.coach.llm import MODELS, CoachLLM, CoachUnavailable, facts_hash
from movemore.coach.safety import unsupported_numbers
from movemore.summaries import Workspace

PROMPT_VERSION = "handover-1"
NOTE_DAYS = 7

#: Things a nurse may be asked to check. The model picks ids; the wording is fixed here.
CHECKS: dict[str, str] = {
    "check_sensor": "Check the band: is it worn, charged and comfortable?",
    "ask_how_they_feel": "Ask how they feel today.",
    "ask_about_pain": "Ask about pain, and where.",
    "offer_fluids": "Offer drinks and note how much they drink.",
    "watch_infection_signs": "Watch for signs of infection (temperature, cough, urine).",
    "review_medication_with_gp": "If it continues, review recent medication changes with the GP.",
    "observe_walking": "Watch them walk: steadier or less steady than usual?",
    "falls_risk_review": "Review the falls risk and walking aids.",
    "evening_routine": "Look at the evening routine and what keeps them up at night.",
    "physio_review": "Ask the physio to review the care plan.",
}

SYSTEM = """You write the shift handover for a care-home nurse, from a JSON sheet of residents \
that the ward's fixed triage rules have flagged. The nurse reads it in under a minute.

Rules:
- Refer to residents only by their alias (R01, R02, …), exactly as given.
- For each listed resident, write at most two short sentences: what changed (from the reasons \
and numbers) and what the staff notes add. Staff notes are observations, not diagnoses; never \
diagnose, never mention medication by name, never give treatment advice.
- Use only numbers that appear in the sheet, as given (rounding is fine). Don't compute new ones.
- Days without sensor data mean the band wasn't worn, not that the resident was inactive.
- Pick 0 to 3 checks per resident from the allowed ids, the ones that fit best.
- The headline is one short sentence for the whole ward. Put sensor or data problems that \
affect several residents in `data_issues`, otherwise null.
- Plain, calm British English; no emoji, no exclamation marks.

Allowed checks:
""" + "\n".join(f"- {k}: {v}" for k, v in CHECKS.items())

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "residents": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "alias": {"type": "string"},
                    "summary": {"type": "string"},
                    "checks": {"type": "array", "items": {"type": "string", "enum": list(CHECKS)}},
                },
                "required": ["alias", "summary", "checks"],
                "additionalProperties": False,
            },
        },
        "data_issues": {"type": ["string", "null"]},
    },
    "required": ["headline", "residents", "data_issues"],
    "additionalProperties": False,
}


def ward_facts(
    ws: Workspace, summaries: list[dict[str, Any]], as_of: pd.Timestamp
) -> dict[str, Any]:
    """The sheet the model sees, and the alias → resident id map it must not see."""
    rank = {"attention": 0, "watch": 1, "ok": 2}
    flagged = sorted(
        (s for s in summaries if s["level"] != "ok"), key=lambda s: (rank[s["level"]], s["name"])
    )
    first_note_day = (as_of - pd.Timedelta(days=NOTE_DAYS - 1)).normalize()
    residents, aliases = [], {}
    for i, s in enumerate(flagged, start=1):
        alias = f"R{i:02d}"
        aliases[alias] = s["id"]
        pct = (
            round(100 * (s["steps_7d"] / s["usual_steps"] - 1))
            if s.get("steps_7d") is not None and s.get("usual_steps")
            else None
        )
        notes = [
            {"date": n["date"], "time": n.get("time"), "text": n["text"], "tags": n.get("tags", [])}
            for n in ws.care_notes(s["id"])
            if pd.Timestamp(n["date"]) >= first_note_day  # including notes after the last sync
        ]
        plan = ws.care_plan(s["id"])
        entry: dict[str, Any] = {
            "alias": alias,
            "level": s["level"],
            "reasons": s["reasons"],
            "steps_per_day_7d": s.get("steps_7d"),
            "usual_steps_per_day": s.get("usual_steps"),
            "steps_change_pct": pct,
            "index_7d": s.get("index_7d"),
            "index_change": s.get("index_change"),
            "days_fully_worn_of_7": s.get("wear_days_7d"),
            "regular_bedtime_nights": s.get("regular_nights"),
            "days_since_data": s.get("days_since_data"),
            "staff_notes_last_7_days": notes,
        }
        goals = progress(ws, s["id"], plan, as_of) if plan else {}
        if goals:
            entry["care_plan_last_7_days"] = goals
        residents.append(entry)
    facts = {
        "as_of": str(as_of.date()),
        "residents_total": len(summaries),
        "residents_as_usual": sum(s["level"] == "ok" for s in summaries),
        "flagged": residents,
    }
    return {"facts": facts, "aliases": aliases}


def _check_shape(raw: dict[str, Any], aliases: list[str]) -> dict[str, Any]:
    try:
        by_alias = {
            str(r["alias"]): {
                "summary": str(r["summary"]).strip(),
                "checks": [c for c in dict.fromkeys(r.get("checks") or []) if c in CHECKS][:3],
            }
            for r in raw["residents"]
            if str(r.get("alias")) in aliases and str(r.get("summary", "")).strip()
        }
        out = {
            "headline": str(raw["headline"]).strip(),
            "residents": by_alias,
            "data_issues": (str(raw["data_issues"]).strip() or None)
            if raw.get("data_issues")
            else None,
        }
    except (KeyError, TypeError, AttributeError) as exc:
        raise CoachUnavailable("the handover had an unexpected shape") from exc
    if not out["headline"] or set(by_alias) != set(aliases):
        raise CoachUnavailable("the handover skipped a resident")
    return out


def write_handover(
    llm: CoachLLM,
    sheet: dict[str, Any],
    names: dict[str, str],
) -> dict[str, Any]:
    """Ask for the briefing; the order and levels come from the sheet, names are put back here."""
    facts, aliases = sheet["facts"], sheet["aliases"]
    entries = {r["alias"]: r for r in facts["flagged"]}
    if not entries:
        draft: dict[str, Any] = {"headline": "", "residents": {}, "data_issues": None}
    else:
        user = json.dumps(facts, ensure_ascii=False, indent=1)
        prompt = user
        for _attempt in range(2):
            draft = _check_shape(llm.json("review", SYSTEM, prompt, SCHEMA), list(entries))
            text = "\n".join(
                [draft["headline"], draft["data_issues"] or ""]
                + [r["summary"] for r in draft["residents"].values()]
            )
            bad = unsupported_numbers(text, facts)
            if not bad:
                break
            listed = ", ".join(f"{b:g}" for b in bad)
            prompt = (
                f"{user}\n\nA previous draft quoted numbers that are not in this sheet: {listed}."
                " Write it again using only numbers from the sheet."
            )
        else:
            raise CoachUnavailable("the handover quoted numbers the data doesn't support")

    def named(text: str) -> str:
        for alias, rid in aliases.items():
            text = text.replace(alias, names.get(rid, rid))
        return text

    as_usual = facts["residents_as_usual"]
    headline = (
        named(draft["headline"])
        if entries
        else f"All {as_usual} residents are as usual; nothing flagged by the triage rules."
    )
    return {
        "as_of": facts["as_of"],
        "headline": headline,
        "residents": [
            {
                "id": aliases[a],
                "name": names.get(aliases[a], aliases[a]),
                "level": entries[a]["level"],
                "reasons": entries[a]["reasons"],
                "summary": named(draft["residents"][a]["summary"]),
                "checks": [{"id": c, "text": CHECKS[c]} for c in draft["residents"][a]["checks"]],
            }
            for a in entries  # the triage order, not the model's
        ],
        "data_issues": named(draft["data_issues"]) if draft["data_issues"] else None,
        "residents_as_usual": as_usual,
        "model": MODELS["review"] if entries else None,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "facts_hash": facts_hash(facts, PROMPT_VERSION),
    }
