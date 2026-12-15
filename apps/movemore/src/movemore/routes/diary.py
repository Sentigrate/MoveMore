"""Diary API: daily diary entries and their tags."""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, HTTPException

from movemore.coach.diary_tags import DIARY_TAGS, clean_tags, tag_note
from movemore.coach.llm import (
    CoachUnavailable,
)
from movemore.context import AppContext
from movemore.schemas import DiaryRequest, DiaryTagsRequest
from movemore.settings import STATIC as STATIC_ROOT

STATIC = STATIC_ROOT / "movemore"
log = logging.getLogger("imm-movemore")


def register(router: APIRouter, ctx: AppContext) -> None:
    coach_enabled = ctx.coach_enabled
    diary_tags_for = ctx.diary_tags_for
    llm = ctx.llm
    load_state = ctx.load_state
    need_person = ctx.need_person
    save_state = ctx.save_state

    @router.get("/api/me/diary")
    def diary_get(date: str | None = None, scope: Literal["day", "week"] = "day") -> dict[str, Any]:
        rid = need_person()
        store = "weekly_diary" if scope == "week" else "diary"
        entries = load_state().get(store, {}).get(rid, {})
        if date is not None:
            try:
                if (
                    not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date)
                    or pd.Timestamp(date).date().isoformat() != date
                ):
                    raise ValueError
            except ValueError as exc:
                raise HTTPException(400, "use YYYY-MM-DD") from exc
            if scope == "week":
                date = (
                    (pd.Timestamp(date) - pd.Timedelta(days=pd.Timestamp(date).weekday()))
                    .date()
                    .isoformat()
                )
            out: dict[str, Any] = {"date": date, "text": entries.get(date, "")}
            if scope == "day":
                out["tags"] = diary_tags_for(rid).get(date)
            return out
        return {"entries": entries, "tags": diary_tags_for(rid) if scope == "day" else {}}

    @router.put("/api/me/diary")
    def diary_put(req: DiaryRequest) -> dict[str, Any]:
        rid = need_person()
        try:
            if (
                not re.fullmatch(r"\d{4}-\d{2}-\d{2}", req.date)
                or pd.Timestamp(req.date).date().isoformat() != req.date
            ):
                raise ValueError
        except ValueError as exc:
            raise HTTPException(400, "use YYYY-MM-DD") from exc
        date = req.date
        if req.scope == "week":
            date = (
                (pd.Timestamp(date) - pd.Timedelta(days=pd.Timestamp(date).weekday()))
                .date()
                .isoformat()
            )
        store = "weekly_diary" if req.scope == "week" else "diary"
        all_diaries = load_state().get(store, {})
        entries = dict(all_diaries.get(rid, {}))
        changed = entries.get(date, "") != req.text.strip()
        if req.text.strip():
            entries[date] = req.text.strip()
        else:
            entries.pop(date, None)
        save_state(**{store: {**all_diaries, rid: entries}})
        out: dict[str, Any] = {"date": date, "text": entries.get(date, "")}
        if req.scope == "day":
            out["tags"] = retag(rid, date, entries.get(date, ""), changed)
        return out

    def save_diary_tags(rid: str, date: str, tags: dict[str, Any] | None) -> None:
        everyone = load_state().get("diary_tags", {})
        mine = dict(everyone.get(rid, {}))
        if tags is None:
            mine.pop(date, None)
        else:
            mine[date] = tags
        save_state(diary_tags={**everyone, rid: mine})

    def retag(rid: str, date: str, text: str, changed: bool) -> dict[str, Any] | None:
        """Tag a saved note with the model; the note is saved either way."""
        current = diary_tags_for(rid).get(date)
        if not text:
            save_diary_tags(rid, date, None)
            return None
        if not changed or not coach_enabled():
            return current
        try:
            tags = {**tag_note(llm, text), "source": "ai"}
        except CoachUnavailable as exc:
            log.warning("diary tagging failed: %s", exc)
            return current
        save_diary_tags(rid, date, tags)
        return tags

    @router.put("/api/me/diary/tags")
    def diary_tags_put(req: DiaryTagsRequest) -> dict[str, Any]:
        rid = need_person()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", req.date):
            raise HTTPException(400, "use YYYY-MM-DD")
        unknown = set(req.tags) - set(DIARY_TAGS)
        if unknown:
            raise HTTPException(400, f"unknown tags: {sorted(unknown)}")
        tags = {**clean_tags(req.model_dump()), "source": "you"}
        save_diary_tags(rid, req.date, tags)
        return {"date": req.date, "tags": tags}
