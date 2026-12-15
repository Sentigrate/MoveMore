"""Coach API: coach settings, the weekly facts and the written weekly review."""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException

from movemore.coach.care_tags import CARE_TAGS
from movemore.coach.diary_tags import DIARY_TAGS
from movemore.coach.facts import monday_of, week_facts
from movemore.coach.llm import (
    MODELS,
    CoachUnavailable,
    credentials_present,
    facts_hash,
)
from movemore.coach.review import PROMPT_VERSION, write_review
from movemore.coach.ward import CHECKS
from movemore.context import AppContext
from movemore.schemas import CoachSettingsRequest
from movemore.settings import STATIC as STATIC_ROOT

STATIC = STATIC_ROOT / "movemore"


def register(router: APIRouter, ctx: AppContext) -> None:
    care_enabled = ctx.care_enabled
    coach_enabled = ctx.coach_enabled
    goals_for = ctx.goals_for
    llm = ctx.llm
    load_state = ctx.load_state
    need_person = ctx.need_person
    save_state = ctx.save_state
    ws = ctx.ws

    @router.get("/api/me/coach")
    def coach_get() -> dict[str, Any]:
        return {
            "enabled": coach_enabled(),
            "care_enabled": care_enabled(),
            "credentials": credentials_present() if not ctx.custom_llm else True,
            "models": MODELS,
            "diary_tags": DIARY_TAGS,
            "care_tags": CARE_TAGS,
            "checks": CHECKS,
        }

    @router.put("/api/me/coach")
    def coach_put(req: CoachSettingsRequest) -> dict[str, Any]:
        changes = {k: v for k, v in req.model_dump().items() if v is not None}
        save_state(coach={**load_state().get("coach", {}), **changes})
        return coach_get()

    def facts_for(rid: str, week: str) -> dict[str, Any]:
        state = load_state()
        return week_facts(
            ws,
            rid,
            week,
            goals_for(rid),
            state.get("diary", {}).get(rid, {}),
            state.get("weekly_diary", {}).get(rid, {}),
            state.get("diary_tags", {}).get(rid, {}),
            baseline_days=ws.cfg.index.min_baseline_days,
        )

    def review_path(rid: str, week: str) -> Path:
        return ws.resident_dir(rid) / "coach" / "reviews" / f"{monday_of(week).date()}.json"

    def checked_week(week: str) -> str:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week):
                raise ValueError
            return str(monday_of(week).date())
        except ValueError as exc:
            raise HTTPException(400, "use YYYY-MM-DD") from exc

    @router.get("/api/me/coach/facts")
    def coach_facts(week: str) -> dict[str, Any]:
        """Exactly what the weekly review sends to the model (shown in Settings)."""
        return facts_for(need_person(), checked_week(week))

    @router.get("/api/me/coach/review")
    def coach_review_get(week: str) -> dict[str, Any]:
        rid, week = need_person(), checked_week(week)
        path = review_path(rid, week)
        review = json.loads(path.read_text()) if path.exists() else None
        fresh = review is not None and review.get("facts_hash") == facts_hash(
            facts_for(rid, week), PROMPT_VERSION
        )
        return {"enabled": coach_enabled(), "review": review, "fresh": fresh}

    @router.post("/api/me/coach/review")
    def coach_review_post(week: str) -> dict[str, Any]:
        rid, week = need_person(), checked_week(week)
        if not coach_enabled():
            raise HTTPException(409, "the coach is off; switch it on in Settings")
        neighbours = []  # the weeks around it, so the coach doesn't reuse their wording
        for offset in (-7, 7):
            other = review_path(rid, str((pd.Timestamp(week) + pd.Timedelta(days=offset)).date()))
            if other.exists():
                with contextlib.suppress(ValueError, KeyError):
                    neighbours.append(json.loads(other.read_text()))
        try:
            review = write_review(llm, facts_for(rid, week), neighbours)
        except CoachUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        path = review_path(rid, week)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(review, indent=2, ensure_ascii=False))
        return {"enabled": True, "review": review, "fresh": True}
