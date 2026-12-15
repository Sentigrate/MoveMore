"""Sensor API: recordings, sensor jobs (status, start, sync) and imports."""

from __future__ import annotations

import contextlib
import json
from typing import Any

import pandas as pd
from distrimuse_imu_mobility.constants import DEFAULT_MOVESENSE_SERIAL
from fastapi import APIRouter, HTTPException

from movemore.context import AppContext
from movemore.schemas import SAFE_NAME, ImportRequest, SensorRequest
from movemore.sensor import Busy, Runner, SensorJobs, subprocess_runner
from movemore.settings import STATIC as STATIC_ROOT

STATIC = STATIC_ROOT / "movemore"


def register(
    router: APIRouter,
    ctx: AppContext,
    sensor_runner: Runner | None = None,
    serial: str | None = None,
) -> SensorJobs:
    jobs = ctx.jobs
    load_state = ctx.load_state
    rec_root = ctx.rec_root
    save_state = ctx.save_state
    selected = ctx.selected
    ws = ctx.ws

    def imported_until(rid: str | None) -> dict[str, pd.Timestamp]:
        """Folder name -> end of the data already imported from it for this person."""
        out: dict[str, pd.Timestamp] = {}
        if rid is None:
            return out
        for meta in (ws.resident_dir(rid) / "uploads").glob("*/upload.json"):
            with contextlib.suppress(ValueError, KeyError, TypeError):
                info = json.loads(meta.read_text())
                end, note = pd.Timestamp(info["end"]), info.get("note", "")
                out[note] = max(end, out.get(note, end))
        return out

    def folder_end(meta: dict[str, Any]) -> pd.Timestamp | None:
        """Last sample of a recording folder as local wall-clock time (as upload.json stores it)."""
        try:
            last = pd.Timestamp(meta["last_sample_utc"])
            return last.tz_convert(meta.get("timezone", "UTC")).tz_localize(None)
        except KeyError, ValueError, TypeError:
            return None

    @router.get("/api/me/recordings")
    def recordings_list() -> dict[str, Any]:
        done = imported_until(selected())
        items = []
        if rec_root.exists():
            for p in sorted(rec_root.iterdir()):
                if not (p / "session.json").exists():
                    continue
                meta = json.loads((p / "session.json").read_text())
                fs = meta.get("sample_rate_hz") or 0
                hours = meta.get("samples", 0) / fs / 3600 if fs else None
                end, seen = folder_end(meta), done.get(p.name)
                # a later sync into the same folder adds data: offer to import it again
                update = end is not None and seen is not None and end > seen + pd.Timedelta("1min")
                items.append(
                    {
                        "name": p.name,
                        "hours": round(hours, 1) if hours else None,
                        "imported": seen is not None,
                        "update": bool(update),
                        "until": end.isoformat() if end is not None else None,
                    }
                )
        return {"recordings": items}

    def sensor_folder() -> str:
        """The recording folder syncs go into: the one used before, else the freshest logger one."""
        saved = load_state().get("sensor_folder")
        if saved and SAFE_NAME.match(saved):
            return str(saved)
        best, best_end = None, None
        if rec_root.exists():
            for p in rec_root.iterdir():
                if (p / "logger_sync.json").exists() and (p / "session.json").exists():
                    end = folder_end(json.loads((p / "session.json").read_text()))
                    if end is not None and (best_end is None or end > best_end):
                        best, best_end = p.name, end
        return best or f"{selected() or 'me'}-sensor"

    def person_name() -> str:
        rid = selected()
        meta = ws.resident_dir(rid) / "meta.json" if rid else None
        return str(json.loads(meta.read_text())["name"]) if meta and meta.exists() else "Me"

    sensors = SensorJobs(
        rec_root,
        jobs,
        folder=sensor_folder,
        person_name=person_name,
        on_status=lambda info: save_state(sensor_status=info),
        runner=sensor_runner or subprocess_runner,
        serial=serial,
    )

    @router.get("/api/me/sensor")
    def sensor_info() -> dict[str, Any]:
        folder = sensor_folder()
        last = None
        meta_path = rec_root / folder / "session.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text())
            end, fs = folder_end(meta), meta.get("sample_rate_hz") or 0
            last = {
                "until": end.isoformat() if end is not None else None,
                "hours": round(meta.get("samples", 0) / fs / 3600, 1) if fs else None,
            }
        return {
            "serial": serial or DEFAULT_MOVESENSE_SERIAL,
            "folder": folder,
            "last_sync": last,
            "status": load_state().get("sensor_status"),
            "job": sensors.current(),
        }

    @router.post("/api/me/sensor/jobs")
    def sensor_start(req: SensorRequest) -> dict[str, Any]:
        if req.erase and req.action != "sync":
            raise HTTPException(400, "erase only goes with a sync")
        try:
            job = sensors.start(req.action, restart=req.restart, erase=req.erase)
        except Busy as exc:
            raise HTTPException(409, "another sensor job is running") from exc
        if req.action == "sync":
            save_state(sensor_folder=sensor_folder())
        return job

    @router.get("/api/me/sensor/jobs/{job_id}")
    def sensor_job(job_id: str) -> dict[str, Any]:
        found = sensors.get(job_id)
        if found is None:
            raise HTTPException(404, "unknown job")
        return found

    @router.post("/api/me/sensor/jobs/{job_id}/cancel")
    def sensor_cancel(job_id: str) -> dict[str, Any]:
        if not sensors.cancel(job_id):
            raise HTTPException(404, "no such running job")
        return {"ok": True}

    @router.post("/api/me/import")
    def import_recording(req: ImportRequest) -> dict[str, Any]:
        if not SAFE_NAME.match(req.name):
            raise HTTPException(400, "bad recording name")
        path = (rec_root / req.name).resolve()
        if path.parent != rec_root or not (path / "session.json").exists():
            raise HTTPException(404, "recording not found")
        rid = selected()
        meta = ws.resident_dir(rid) / "meta.json" if rid else None
        name = json.loads(meta.read_text())["name"] if meta and meta.exists() else "Me"
        return jobs.submit(path, name)

    @router.get("/api/me/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        found = jobs.get(job_id)
        if found is None:
            raise HTTPException(404, "unknown job")
        return found

    return sensors
