"""imm-dashboard: the mobility-index web app (live stream + analytics).

    make setup
    uv run imm-dashboard                 # http://127.0.0.1:8765
    uv run imm-dashboard --seed-demo     # first import demo people (NHANES / simulated history)

Serves a static single-page app plus a JSON/SSE API. Binds to localhost by default: the live
page can start Bluetooth sessions and the workspace holds personal data.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from threading import Lock
from typing import Annotated, Any

import pandas as pd
from distrimuse_imu_mobility.constants import DEFAULT_MOVESENSE_SERIAL
from distrimuse_imu_mobility.streaming.engine import StreamEngine
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from movemore.jobs import ImportJobs
from movemore.nhanes_library import DEFAULT_CACHE, Source, raw_participants, study_participant
from movemore.nhanes_profiles import DEFAULT_STUDY, StudyProfiles
from movemore.schemas import LOOPBACK
from movemore.settings import STATIC, AppPaths, app_config
from movemore.storage import Progress
from movemore.summaries import Workspace

log = logging.getLogger("imm-dashboard")


class StartRequest(BaseModel):
    source: str  # "sim" | "replay" | "ble"
    serial: str | None = None
    address: str | None = None
    path: str | None = None
    speed: float = 1.0
    record: bool = False
    record_name: str | None = None


def create_app(
    workspace: Workspace | None = None,
    recordings: Path | None = None,
    nhanes_cache: Path = DEFAULT_CACHE,
    nhanes_study: Path = DEFAULT_STUDY,
) -> FastAPI:
    cfg = workspace.cfg if workspace is not None else app_config(personal=False)
    ws = workspace or Workspace.default(cfg)
    recording_root = AppPaths.resolve(recordings=recordings).recordings
    engine = StreamEngine(cfg)
    jobs = ImportJobs(ws)
    nhanes_cache = nhanes_cache.expanduser().resolve()
    profiles = StudyProfiles(nhanes_study, cfg.index)
    nhanes_jobs: dict[tuple[Source, int], str] = {}
    nhanes_lock = Lock()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        with contextlib.suppress(Exception):
            await engine.stop()
        jobs.shutdown()

    app = FastAPI(title="IMU Mobility Index", docs_url="/api/docs", lifespan=lifespan)
    app.state.engine, app.state.workspace, app.state.jobs = engine, ws, jobs
    app.state.recordings = recording_root
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    def known(rid: str) -> None:
        if rid not in {r["id"] for r in ws.residents()}:
            raise HTTPException(404, "unknown person")

    def local_recording(path: str) -> Path:
        """A path under the recordings folder; the dashboard never reads elsewhere."""
        p = (recording_root / Path(path).expanduser()).resolve()
        if not p.is_relative_to(recording_root.resolve()):
            raise HTTPException(403, f"only recordings under {recording_root} can be used")
        if not p.exists():
            raise HTTPException(404, f"{p} not found")
        return p

    # --- live stream -------------------------------------------------------------------------

    @app.post("/api/stream/start")
    async def stream_start(req: StartRequest) -> dict[str, Any]:
        from distrimuse_imu_mobility.streaming.sources import (
            MovesenseSource,
            ReplaySource,
            SimulatedSource,
        )

        source: Any
        if req.source == "sim":
            source = SimulatedSource(speed=req.speed)
        elif req.source == "replay":
            if not req.path:
                raise HTTPException(400, "replay needs a path")
            path = local_recording(req.path)
            try:
                source = ReplaySource(path, speed=req.speed)
            except Exception as exc:
                raise HTTPException(400, f"cannot read {path.name}: {exc}") from exc
        elif req.source == "ble":
            source = MovesenseSource(
                serial=req.serial or DEFAULT_MOVESENSE_SERIAL, address=req.address or None
            )
        else:
            raise HTTPException(400, f"unknown source {req.source!r}")
        record_to = None
        if req.record:
            name = req.record_name or f"live-{uuid.uuid4().hex[:6]}"
            record_to = recording_root / name
        await engine.start(source, record_to)
        return {
            "ok": True,
            "source": source.label,
            "recording": str(record_to) if record_to else None,
        }

    @app.post("/api/stream/stop")
    async def stream_stop() -> dict[str, Any]:
        await engine.stop()
        return {"ok": True}

    @app.get("/api/stream/events")
    async def stream_events(request: Request) -> StreamingResponse:
        async def gen() -> AsyncIterator[str]:
            q = engine.subscribe()
            try:
                yield f"data: {json.dumps(engine.snapshot())}\n\n"
                while not await request.is_disconnected():
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    yield f"data: {json.dumps(ev)}\n\n"
            finally:
                engine.unsubscribe(q)

        return StreamingResponse(
            gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/api/devices")
    async def devices() -> dict[str, Any]:
        try:
            from distrimuse_imu_mobility.devices.movesense.ble import find_devices

            found = await find_devices(timeout=5.0)
        except Exception as exc:
            return {"devices": [], "error": str(exc)}
        return {"devices": [d.__dict__ for d in found]}

    @app.get("/api/recordings")
    def recordings_list() -> dict[str, Any]:
        items = []
        if recording_root.exists():
            for p in sorted(recording_root.iterdir()):
                if (p / "session.json").exists():
                    meta = json.loads((p / "session.json").read_text())
                    items.append(
                        {
                            "path": str(p),
                            "name": p.name,
                            "hours": round(
                                meta.get("samples", 0) / meta.get("sample_rate_hz", 104) / 3600, 2
                            ),
                        }
                    )
        return {"recordings": items, "folder": str(recording_root)}

    # --- analytics -----------------------------------------------------------------------------

    @app.get("/api/residents")
    def residents() -> dict[str, Any]:
        return {"residents": ws.residents()}

    @app.get("/api/ward")
    def ward(group: str | None = None) -> dict[str, Any]:
        """Everyone's last four weeks with MoveMore's triage level and reasons.

        Each person is read as of their own most recent day, so recordings from different
        periods can sit side by side; a care ward would share one "today".
        """
        people = [p for p in ws.residents() if p.get("last_day")]
        groups = sorted({p.get("group") or "Other" for p in people})
        default = "Demo ward" if "Demo ward" in groups else "All"
        chosen = group if group in [*groups, "All"] else default
        members = [p for p in people if chosen == "All" or (p.get("group") or "Other") == chosen]
        rank = {"attention": 0, "watch": 1, "ok": 2}
        rows = [ws.care_summary(p["id"], pd.Timestamp(p["last_day"])) for p in members]
        rows.sort(key=lambda r: (rank[r["level"]], r["name"]))
        return {"group": chosen, "groups": ["All", *groups], "residents": rows}

    @app.get("/api/nhanes")
    def nhanes_catalog() -> dict[str, Any]:
        raw = [p.describe(ws) for p in raw_participants().values()]
        study = [
            participant.describe(ws) | (profiles.summary(participant.seqn) or {})
            for path in sorted(nhanes_cache.glob("*.json"))
            if (participant := study_participant(path)) is not None
        ]
        return {"raw": raw, "study": study}

    @app.get("/api/nhanes/profile/{seqn}")
    def nhanes_profile(seqn: int) -> dict[str, Any]:
        profile = profiles.profile(seqn)
        if profile is None:
            raise HTTPException(404, "No NHANES study profile for this participant")
        return profile

    @app.post("/api/nhanes/{source}/{seqn}")
    def nhanes_import(source: Source, seqn: int) -> dict[str, Any]:
        participant = (
            raw_participants().get(seqn)
            if source == "raw"
            else study_participant(nhanes_cache / f"{seqn}.json")
        )
        if participant is None:
            raise HTTPException(404, "NHANES participant is unavailable in this source")

        def load(progress: Progress) -> str:
            return participant.load(ws, progress)

        key = (source, seqn)
        with nhanes_lock:
            if participant.ready(ws):
                return {"state": "done", "resident": participant.resident_id}
            previous = jobs.get(nhanes_jobs.get(key, ""))
            if previous and previous["state"] == "running":
                return previous
            job = jobs.submit_work(load)
            nhanes_jobs[key] = job["id"]
            return job

    @app.get("/api/residents/{rid}/day/{date}")
    def resident_day(rid: str, date: str) -> dict[str, Any]:
        known(rid)
        return ws.day(rid, date)

    @app.get("/api/residents/{rid}/trends")
    def resident_trends(rid: str) -> dict[str, Any]:
        known(rid)
        return ws.trends(rid)

    @app.delete("/api/residents/{rid}")
    def resident_delete(rid: str) -> dict[str, Any]:
        known(rid)
        ws.delete(rid)
        return {"ok": True}

    @app.post("/api/uploads")
    async def upload(
        name: Annotated[str, Form()], file: Annotated[UploadFile, File()]
    ) -> dict[str, Any]:
        tmp = Path(tempfile.mkdtemp(prefix="imm-upload-"))
        target = tmp / Path(file.filename or "upload.csv").name
        with target.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
        return jobs.submit(target, name, cleanup=tmp)

    @app.post("/api/import-recording")
    def import_recording(
        name: Annotated[str, Form()], path: Annotated[str, Form()]
    ) -> dict[str, Any]:
        """Import a recording folder from the recordings directory (no upload needed)."""
        return jobs.submit(local_recording(path), name)

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        found = jobs.get(job_id)
        if found is None:
            raise HTTPException(404, "unknown job")
        return found

    return app


def seed_demo(ws: Workspace, n_nhanes: int = 2) -> None:
    """Populate the workspace with demo people, if the datasets are available locally."""
    from distrimuse_imu_mobility.io.base import DatasetMissing
    from distrimuse_imu_mobility.io.nhanes import load_nhanes

    have = {r["id"] for r in ws.residents()}
    try:
        for i, lr in enumerate(load_nhanes(n_nhanes)):
            name = f"Demo NHANES {lr.rec.meta['seqn']}"
            if name.lower().replace(" ", "-") in have:
                continue
            log.info("seeding %s (%d/%d) — a few minutes", name, i + 1, n_nhanes)
            ws.import_recording(lr.rec, name, note="NHANES 2011-14 free-living demo")
    except DatasetMissing as exc:
        log.warning("NHANES not available, skipping real demo people: %s", exc)
    residents = ws.residents()
    if "demo-simulated-history" not in have and residents:
        source = ws.daily(residents[0]["id"])
        if int(source["valid_day"].sum()) >= 3:
            ws.import_daily_only(
                _simulated_daily(source, seed=5),
                "Demo simulated history",
                "120 days resampled from one NHANES person's real days, with a 20 % decline "
                "injected from day 60 over 30 days. Daily metrics only (no minute detail).",
            )


def _simulated_daily(daily: Any, seed: int) -> Any:
    """120 days resampled from real valid days, with a 20 %/month decline from day 60."""
    import numpy as np
    from distrimuse_imu_mobility.simulation import simulated_resident

    valid = daily[daily["valid_day"].astype(bool)]
    sim = simulated_resident(valid, 120, np.random.default_rng(seed), 0.08, (60, 30, 0.2))
    sim = sim.drop(columns="true_decline")
    sim.index = sim.index + (daily.index.max() - sim.index.max())
    return sim


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--host", default="127.0.0.1", help="address to bind (default: localhost only)")
    p.add_argument("--port", type=int, default=8765, help="port to serve on")
    p.add_argument(
        "--seed-demo",
        action="store_true",
        help="import demo people (NHANES / simulated history) before serving",
    )
    p.add_argument(
        "--config",
        default=None,
        help="metrics YAML for uploads (default: the bundled engine config); the live view "
        "always uses the native online detector",
    )
    p.add_argument("--workspace", type=Path, help="workspace directory (or IMM_WORKSPACE)")
    p.add_argument("--recordings", type=Path, help="recording directory (or IMM_RECORDINGS)")
    p.add_argument(
        "--nhanes-cache", type=Path, default=DEFAULT_CACHE, help="NHANES study daily-metrics cache"
    )
    p.add_argument(
        "--nhanes-study",
        type=Path,
        default=DEFAULT_STUDY,
        help="person-level table of the NHANES extension run (population profiles)",
    )
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if args.host not in LOOPBACK:
        log.warning("the dashboard has no access key; %s exposes all workspace data", args.host)
    paths = AppPaths.resolve(args.workspace, args.recordings)
    ws = Workspace.default(app_config(args.config, personal=False), paths.workspace)
    if args.seed_demo:
        seed_demo(ws)
    uvicorn.run(
        create_app(
            ws,
            recordings=paths.recordings,
            nhanes_cache=args.nhanes_cache,
            nhanes_study=args.nhanes_study,
        ),
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
