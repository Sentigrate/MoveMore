"""Personal API: the person, view mode, goals and day and period views."""

from __future__ import annotations

from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException

from movemore.context import AppContext
from movemore.schemas import GOALS, VERSION, GoalsRequest, ModeRequest, SelectRequest
from movemore.settings import STATIC as STATIC_ROOT
from movemore.workouts import drop_workout_steps

STATIC = STATIC_ROOT / "movemore"


def register(router: APIRouter, ctx: AppContext) -> None:
    goals_for = ctx.goals_for
    load_state = ctx.load_state
    need_person = ctx.need_person
    rec_root = ctx.rec_root
    save_state = ctx.save_state
    selected = ctx.selected
    ws = ctx.ws

    @router.get("/api/me")
    def me() -> dict[str, Any]:
        rid = selected()
        people = ws.residents()
        current = next((p for p in people if p["id"] == rid), None)
        return {
            "person": current,
            "people": [
                {k: p.get(k) for k in ("id", "name", "first_day", "last_day", "days", "group")}
                for p in people
            ],
            "mode": load_state().get("mode", "personal"),
            "baseline_days": ws.cfg.index.min_baseline_days,
            "measurement": {
                "config_version": ws.cfg.version,
                "step_backend": ws.cfg.steps.backend,
                "model": ws.cfg.steps.learned_model,
                "note": (
                    "New recordings use this method. Earlier recordings retain their "
                    "original results; index baselines are separated by measurement version."
                ),
            },
            "version": VERSION,
            "workspace": str(ws.root),
            "recordings_folder": str(rec_root),
        }

    @router.post("/api/me/mode")
    def set_mode(req: ModeRequest) -> dict[str, Any]:
        if req.mode not in ("personal", "care"):
            raise HTTPException(400, "mode is personal or care")
        save_state(mode=req.mode)
        return {"ok": True}

    @router.post("/api/me/select")
    def select(req: SelectRequest) -> dict[str, Any]:
        if req.rid not in {r["id"] for r in ws.residents()}:
            raise HTTPException(404, "unknown person")
        save_state(person=req.rid)
        return {"ok": True}

    @router.get("/api/me/goals")
    def goals_get() -> dict[str, Any]:
        return {"goals": goals_for(need_person()), "limits": GOALS}

    @router.put("/api/me/goals")
    def goals_put(req: GoalsRequest) -> dict[str, Any]:
        rid = need_person()
        new = goals_for(rid)
        for k, v in req.goals.items():
            spec = GOALS.get(k)
            if spec is None or not spec["min"] <= v <= spec["max"]:
                raise HTTPException(400, f"goal {k} out of range")
            new[k] = float(v)
        save_state(goals={**load_state().get("goals", {}), rid: new})
        return {"goals": new, "limits": GOALS}

    @router.get("/api/me/day/{date}")
    def day(date: str) -> dict[str, Any]:
        rid = need_person()
        try:
            pd.Timestamp(date)
        except ValueError as exc:
            raise HTTPException(400, "bad date") from exc
        out = ws.day(rid, date)
        out["usual"] = ws.personal_reference(rid, date)
        row = ws.period(rid, date, date)["days"][0]  # the same numbers the goals use
        keys = (
            "sitting_min",
            "longest_sitting_min",
            "brisk_min",
            "brisk_sensor_min",
            "workout_min",
        )
        out["sitting"] = {k: row.get(k) for k in keys}
        out["workouts"] = row["workouts"]
        out["after_drinks"] = row["after_drinks"]
        out["steps_removed"] = drop_workout_steps(out, ws.workouts(rid))
        if out.get("minutes") is not None and not out["minutes"]["t"]:
            del out["minutes"]  # a day without sensor data (e.g. only a logged workout)
            out.pop("hourly_steps", None)
        return out

    @router.get("/api/me/period")
    def period(start: str, end: str) -> dict[str, Any]:
        rid = need_person()
        try:
            if (pd.Timestamp(end) - pd.Timestamp(start)).days > 62:
                raise HTTPException(400, "period too long")
            return ws.period(rid, start, end)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
