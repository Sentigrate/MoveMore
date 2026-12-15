"""Care API: ward overview, care notes, care plans and the handover sheet."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException

from movemore.care_plan import PLAN_LIMITS, clean_plan, progress, suggest
from movemore.coach.care_tags import CARE_TAGS, clean_care_tags, tag_care_note
from movemore.coach.llm import (
    CoachUnavailable,
    facts_hash,
)
from movemore.coach.ward import PROMPT_VERSION as HANDOVER_PROMPT
from movemore.coach.ward import ward_facts, write_handover
from movemore.context import AppContext
from movemore.schemas import CareNoteRequest, CareNoteTagsRequest, CarePlanRequest
from movemore.settings import STATIC as STATIC_ROOT

STATIC = STATIC_ROOT / "movemore"
log = logging.getLogger("imm-movemore")


def register(router: APIRouter, ctx: AppContext) -> None:
    care_enabled = ctx.care_enabled
    llm = ctx.llm
    ws = ctx.ws

    def ward(
        group: str | None,
    ) -> tuple[str | None, list[str], pd.Timestamp | None, list[dict[str, Any]]]:
        """The chosen group, all groups, the group's "today" and its residents' summaries."""
        people = ws.residents()
        groups = sorted({p.get("group") or "Other" for p in people})
        chosen = group if group in groups else ("Demo ward" if "Demo ward" in groups else None)
        if chosen is None and groups:
            chosen = groups[0]
        members = [p for p in people if (p.get("group") or "Other") == chosen and p.get("last_day")]
        if not members:
            return chosen, groups, None, []
        # "today" for this group: its most recent data (a demo ward or a paused pilot stays usable)
        as_of = pd.Timestamp(max(p["last_day"] for p in members))
        rank = {"attention": 0, "watch": 1, "ok": 2}
        rows = [ws.care_summary(p["id"], as_of) for p in members]
        rows.sort(key=lambda r: (rank[r["level"]], r["name"]))
        return chosen, groups, as_of, rows

    @router.get("/api/care/overview")
    def care_overview(group: str | None = None) -> dict[str, Any]:
        chosen, groups, as_of, rows = ward(group)
        if as_of is None:
            return {"group": chosen, "groups": groups, "as_of": None, "residents": []}
        for r in rows:
            notes = ws.care_notes(r["id"])
            r["latest_note"] = notes[0] if notes else None
            plan = ws.care_plan(r["id"])
            r["plan_progress"] = progress(ws, r["id"], plan, as_of) if plan else {}
        return {"group": chosen, "groups": groups, "as_of": str(as_of.date()), "residents": rows}

    def known_resident(rid: str) -> str:
        if rid not in {r["id"] for r in ws.residents()}:
            raise HTTPException(404, "unknown resident")
        return rid

    @router.get("/api/care/residents/{rid}/notes")
    def care_notes_get(rid: str) -> dict[str, Any]:
        return {"notes": ws.care_notes(known_resident(rid)), "tags": CARE_TAGS}

    @router.post("/api/care/residents/{rid}/notes")
    def care_note_add(rid: str, req: CareNoteRequest) -> dict[str, Any]:
        rid = known_resident(rid)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", req.date) or (
            req.time and not re.fullmatch(r"\d{2}:\d{2}", req.time)
        ):
            raise HTTPException(400, "use YYYY-MM-DD and HH:MM")
        try:
            pd.Timestamp(f"{req.date} {req.time or '00:00'}")
        except ValueError as exc:
            raise HTTPException(400, "bad date or time") from exc
        note = ws.add_care_note(
            rid,
            {"date": req.date, "time": req.time, "text": req.text.strip(), "author": req.author},
        )
        if care_enabled():
            try:
                tags = tag_care_note(llm, note["text"])
                note = ws.update_care_note(rid, note["id"], tags=tags, tag_source="ai") or note
            except CoachUnavailable as exc:
                log.warning("care note tagging failed: %s", exc)
        return note

    @router.put("/api/care/residents/{rid}/notes/{note_id}/tags")
    def care_note_tags(rid: str, note_id: str, req: CareNoteTagsRequest) -> dict[str, Any]:
        unknown = set(req.tags) - set(CARE_TAGS)
        if unknown:
            raise HTTPException(400, f"unknown tags: {sorted(unknown)}")
        note = ws.update_care_note(
            known_resident(rid), note_id, tags=clean_care_tags(req.tags), tag_source="you"
        )
        if note is None:
            raise HTTPException(404, "unknown note")
        return note

    @router.delete("/api/care/residents/{rid}/notes/{note_id}")
    def care_note_delete(rid: str, note_id: str) -> dict[str, Any]:
        if not ws.delete_care_note(known_resident(rid), note_id):
            raise HTTPException(404, "unknown note")
        return {"ok": True}

    def resident_today(rid: str) -> pd.Timestamp:
        daily = ws.daily(rid)
        return pd.Timestamp(daily.index.max()) if len(daily) else pd.Timestamp.now().normalize()

    @router.get("/api/care/residents/{rid}/plan")
    def care_plan_get(rid: str) -> dict[str, Any]:
        rid = known_resident(rid)
        plan, as_of = ws.care_plan(rid), resident_today(rid)
        return {
            "plan": plan,
            "limits": PLAN_LIMITS,
            "suggest": suggest(ws, rid, as_of),
            "progress": progress(ws, rid, plan, as_of) if plan else {},
            "as_of": str(as_of.date()),
        }

    @router.put("/api/care/residents/{rid}/plan")
    def care_plan_put(rid: str, req: CarePlanRequest) -> dict[str, Any]:
        rid = known_resident(rid)
        try:
            plan = clean_plan(req.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        plan["set_on"] = str(pd.Timestamp.now().date())
        ws.save_care_plan(rid, plan)
        return care_plan_get(rid)

    def handover_sheet(group: str | None) -> tuple[str, dict[str, Any], dict[str, str]]:
        chosen, _groups, as_of, rows = ward(group)
        if as_of is None or chosen is None:
            raise HTTPException(404, "no residents with data in this group")
        return chosen, ward_facts(ws, rows, as_of), {r["id"]: r["name"] for r in rows}

    def handover_path(group: str, as_of: str) -> Path:
        slug = re.sub(r"[^a-z0-9]+", "-", group.lower()).strip("-") or "ward"
        return ws.root / "care" / "handover" / slug / f"{as_of}.json"

    @router.get("/api/care/handover/facts")
    def care_handover_facts(group: str | None = None) -> dict[str, Any]:
        """Exactly what the handover sends to the model: pseudonyms, no names."""
        return handover_sheet(group)[1]["facts"]

    @router.get("/api/care/handover")
    def care_handover_get(group: str | None = None) -> dict[str, Any]:
        chosen, sheet, _names = handover_sheet(group)
        path = handover_path(chosen, sheet["facts"]["as_of"])
        saved = json.loads(path.read_text()) if path.exists() else None
        fresh = saved is not None and saved.get("facts_hash") == facts_hash(
            sheet["facts"], HANDOVER_PROMPT
        )
        return {"enabled": care_enabled(), "handover": saved, "fresh": fresh}

    @router.post("/api/care/handover")
    def care_handover_post(group: str | None = None) -> dict[str, Any]:
        if not care_enabled():
            raise HTTPException(409, "AI for the care team is off; switch it on in Settings")
        chosen, sheet, names = handover_sheet(group)
        try:
            handover = write_handover(llm, sheet, names)
        except CoachUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        path = handover_path(chosen, sheet["facts"]["as_of"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(handover, indent=2, ensure_ascii=False))
        return {"enabled": True, "handover": handover, "fresh": True}
