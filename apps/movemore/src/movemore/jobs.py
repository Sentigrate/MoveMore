"""Background import jobs shared by the dashboard and MoveMore (one worker, polled via the API)."""

from __future__ import annotations

import logging
import shutil
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from movemore.storage import Progress
from movemore.summaries import Workspace

log = logging.getLogger("imm-jobs")
SHORT_SESSION_S = 3 * 3600


class ImportJobs:
    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.jobs: dict[str, dict[str, Any]] = {}

    def submit(self, path: Path, name: str, cleanup: Path | None = None) -> dict[str, Any]:
        """Queue ``path`` (any format ``load_any`` reads) for import as person ``name``."""

        def load(progress: Progress) -> str:
            from distrimuse_imu_mobility.devices.movesense.formats import load_any

            progress(0.02, "reading file")
            rec = load_any(path, subject=name)
            # Non-wear detection needs 60 min windows; supervised short sessions are worn.
            short = rec.duration_s < SHORT_SESSION_S
            if short:
                progress(0.05, "short session (< 3 h): treating as worn")
            return self.ws.import_recording(rec, name, progress, note=path.name, assume_worn=short)

        return self.submit_work(load, cleanup=cleanup)

    def submit_work(
        self, load: Callable[[Progress], str], cleanup: Path | None = None
    ) -> dict[str, Any]:
        """Queue an import that reports progress and returns its workspace person ID."""
        job_id = uuid.uuid4().hex[:10]
        self.jobs[job_id] = {
            "id": job_id,
            "state": "running",
            "progress": 0.0,
            "message": "queued",
            "resident": None,
        }
        self.pool.submit(self._run, job_id, load, cleanup)
        return self.jobs[job_id]

    def get(self, job_id: str) -> dict[str, Any] | None:
        return self.jobs.get(job_id)

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _run(self, job_id: str, load: Callable[[Progress], str], cleanup: Path | None) -> None:
        job = self.jobs[job_id]

        def progress(frac: float, msg: str) -> None:
            job.update(progress=frac, message=msg)

        try:
            job["resident"] = load(progress)
            job["state"] = "done"
        except Exception as exc:
            log.exception("import failed")
            job.update(state="error", message=str(exc))
        finally:
            if cleanup is not None:
                shutil.rmtree(cleanup, ignore_errors=True)
