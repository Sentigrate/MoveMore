"""Workout API: workout types, logging and deleting workouts."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException

from movemore.context import AppContext
from movemore.schemas import WorkoutRequest
from movemore.settings import STATIC as STATIC_ROOT
from movemore.workouts import (
    CONTEXT_TYPES,
    DEFAULT_DURATION_MIN,
    INTENSITY_WEIGHT,
    WORKOUT_TYPES,
)

STATIC = STATIC_ROOT / "movemore"


def register(router: APIRouter, ctx: AppContext) -> None:
    need_person = ctx.need_person
    selected = ctx.selected
    ws = ctx.ws

    @router.get("/api/me/workout-types")
    def workout_types() -> dict[str, Any]:
        labels: list[str] = []  # your own "other" names, most recent first, for one-tap reuse
        rid = selected()
        for w in reversed(ws.workouts(rid) if rid else []):
            if w.get("label") and w["label"] not in labels:
                labels.append(w["label"])
        return {
            "types": WORKOUT_TYPES,
            "weights": INTENSITY_WEIGHT,
            "context": sorted(CONTEXT_TYPES),
            "default_min": DEFAULT_DURATION_MIN,
            "recent_labels": labels[:8],
        }

    @router.post("/api/me/workouts")
    def workout_add(req: WorkoutRequest) -> dict[str, Any]:
        rid = need_person()
        if req.type not in WORKOUT_TYPES:
            raise HTTPException(400, "unknown workout type")
        intensity = req.intensity or WORKOUT_TYPES[req.type]
        if intensity not in INTENSITY_WEIGHT:
            raise HTTPException(400, "unknown intensity")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", req.date) or not re.fullmatch(
            r"\d{2}:\d{2}", req.start
        ):
            raise HTTPException(400, "use YYYY-MM-DD and HH:MM")
        try:
            pd.Timestamp(f"{req.date} {req.start}")
        except ValueError as exc:
            raise HTTPException(400, "bad date or time") from exc
        label = " ".join(req.label.split())
        if req.type == "other" and not label:
            raise HTTPException(400, "say what the activity was")
        item = {
            "date": req.date,
            "start": req.start,
            "duration_min": float(req.duration_min),
            "type": req.type,
            "intensity": intensity,
            "note": req.note,
            **({"label": label} if req.type == "other" else {}),
        }
        return ws.add_workout(rid, item)

    @router.delete("/api/me/workouts/{workout_id}")
    def workout_delete(workout_id: str) -> dict[str, Any]:
        if not ws.delete_workout(need_person(), workout_id):
            raise HTTPException(404, "unknown workout")
        return {"ok": True}
