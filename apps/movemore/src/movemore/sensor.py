"""Sync the Movesense from the MoveMore app: background jobs around the ``imm-logger`` commands.

The web server never talks Bluetooth itself. A job runs the same commands as the terminal
(``python -m distrimuse_imu_mobility.cli.logger ... --json``) in a child process, turns their JSON
events into progress, and chains the steps of a sync: stop the log, download it, optionally restart
logging, then import the recording folder into the workspace. Erasing the sensor happens only
through the command's own ``sync --erase``, which erases after every log is imported and verified.

Bluetooth permission belongs to the program that started the server: start MoveMore from the
Terminal (``uv run imm-movemore``) for this page to work.
"""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from movemore.jobs import ImportJobs

#: ``runner(args, on_line, cancel) -> exit code``: runs one logger command, feeding output lines.
Runner = Callable[[list[str], Callable[[str], None], threading.Event], int]

#: Bluetooth errors are reported in the text of bleak's exceptions, inside any output line.
BT_OFF = ("POWERED_OFF", "turned off")
BT_DENIED = ("UNAUTHORIZED", "not authorized")
#: Exit codes of a process macOS killed for missing Bluetooth permission (SIGABRT).
NO_BLUETOOTH = {134, -6}


class Busy(Exception):
    """Another sensor job is running."""


def parse_event(line: str) -> dict[str, Any] | None:
    """The JSON event of one ``imm-logger --json`` output line, or None for other output."""
    if not line.startswith("{"):
        return None
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) and "event" in event else None


def subprocess_runner(
    args: list[str], on_line: Callable[[str], None], cancel: threading.Event
) -> int:
    cmd = [sys.executable, "-u", "-m", "distrimuse_imu_mobility.cli.logger", *args]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    assert proc.stdout is not None
    fd, buf = proc.stdout.fileno(), b""
    while True:
        if cancel.is_set():
            proc.terminate()
            break
        ready, _, _ = select.select([fd], [], [], 0.5)
        if ready:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk
            *lines, buf = re.split(rb"[\r\n]+", buf)
            for line in lines:
                if line.strip():
                    on_line(line.decode(errors="replace").strip())
        elif proc.poll() is not None:
            break
    if buf.strip():
        on_line(buf.decode(errors="replace").strip())
    try:
        return proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait()


def step_list(action: str, restart: bool, erase: bool) -> list[dict[str, str]]:
    def step(key: str, label: str) -> dict[str, str]:
        return {"key": key, "label": label, "state": "pending"}

    if action == "status":
        return [step("status", "Look for the sensor")]
    if action == "start":
        return [step("start", "Start logging")]
    steps = [step("stop", "Stop logging"), step("download", "Download the recording")]
    if erase:
        steps.append(step("erase", "Check it is saved, then erase the sensor"))
    if restart:
        steps.append(step("start", "Start logging again"))
    steps.append(step("import", "Import into MoveMore"))
    return steps


class SensorJobs:
    """One sensor job at a time; the state is polled by the page."""

    def __init__(
        self,
        recordings: Path,
        imports: ImportJobs,
        folder: Callable[[], str],
        person_name: Callable[[], str],
        on_status: Callable[[dict[str, Any]], None],
        runner: Runner = subprocess_runner,
        serial: str | None = None,
        rate: int = 26,
    ) -> None:
        self.recordings, self.imports = recordings, imports
        self.folder, self.person_name, self.on_status = folder, person_name, on_status
        self.runner, self.serial, self.rate = runner, serial, rate
        self._lock = threading.Lock()
        self._job: dict[str, Any] | None = None
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    # --- public ----------------------------------------------------------------------------

    def current(self) -> dict[str, Any] | None:
        with self._lock:
            return self._snapshot()

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._snapshot() if self._job and self._job["id"] == job_id else None

    def start(self, action: str, restart: bool = True, erase: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._job and self._job["state"] == "running":
                raise Busy
            self._cancel = threading.Event()
            self._job = {
                "id": uuid.uuid4().hex[:10],
                "action": action,
                "state": "running",
                "phase": "starting",
                "progress": 0.0,
                "message": "Looking for the sensor",
                "hint": None,
                "steps": step_list(action, restart, erase),
                "download": None,
                "result": None,
                "log": deque(maxlen=40),
                "started": time.time(),
                "finished": None,
                "options": {"restart": restart, "erase": erase},
            }
            self._thread = threading.Thread(
                target=self._run, args=(self._job, action, restart, erase), daemon=True
            )
            self._thread.start()
            return dict(self._snapshot() or {})

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            if not self._job or self._job["id"] != job_id or self._job["state"] != "running":
                return False
        self._cancel.set()
        return True

    def shutdown(self) -> None:
        self._cancel.set()
        if self._thread:
            self._thread.join(timeout=5)

    # --- internals -------------------------------------------------------------------------

    def _snapshot(self) -> dict[str, Any] | None:
        if self._job is None:
            return None
        job = dict(self._job)
        job["log"] = list(self._job["log"])
        job["steps"] = [dict(s) for s in self._job["steps"]]
        return job

    def _set(self, job: dict[str, Any], **changes: Any) -> None:
        with self._lock:
            job.update(changes)

    def _step(self, job: dict[str, Any], key: str, state: str) -> None:
        with self._lock:
            for s in job["steps"]:
                if s["key"] == key:
                    s["state"] = state

    def _args(self, *args: str) -> list[str]:
        return [*(["--serial", self.serial] if self.serial else []), *args]

    def _command(
        self, job: dict[str, Any], args: list[str], on_line: Callable[[str], object]
    ) -> int:
        def feed(line: str) -> None:
            line = line.strip()
            with self._lock:
                job["log"].append(line)
            on_line(line)

        return self.runner(self._args(*args), feed, self._cancel)

    @staticmethod
    def _bluetooth_problem(text: str) -> str | None:
        """What is wrong with Bluetooth itself (not with the sensor), if the text says so."""
        if any(k in text for k in BT_OFF):
            return "Bluetooth is turned off on this computer. Switch it on, then try again."
        if any(k in text for k in BT_DENIED):
            return (
                "macOS has not allowed this program to use Bluetooth (System Settings, Privacy & "
                "Security, Bluetooth). Or start MoveMore from the Terminal: uv run imm-movemore."
            )
        return None

    def _waiting(self, job: dict[str, Any], line: str) -> dict[str, Any] | None:
        """Show Bluetooth and wake-up hints; returns the line's event for further handling."""
        event = parse_event(line)
        if problem := self._bluetooth_problem(line):
            self._set(job, hint=problem, message="Waiting for Bluetooth")
        elif event and event["event"] == "waiting":
            self._set(job, hint="Tap the sensor to wake it", message="Waiting for the sensor")
        return event

    def _run(self, job: dict[str, Any], action: str, restart: bool, erase: bool) -> None:
        try:
            if action == "status":
                self._do_status(job)
            elif action == "start":
                self._do_start(job)
            else:
                self._do_sync(job, restart, erase)
        except Exception as exc:  # a job must always end in a state the page can show
            self._finish(job, "error", f"Something went wrong: {exc}")

    def _finish(self, job: dict[str, Any], state: str, message: str, **extra: Any) -> None:
        self._set(
            job,
            state=state,
            message=message,
            hint=extra.pop("hint", None),
            finished=time.time(),
            progress=1.0 if state == "done" else job["progress"],
            **extra,
        )

    def _failed(self, job: dict[str, Any], code: int, what: str) -> None:
        hint = self._stopped_hint(job)
        if self._cancel.is_set():
            self._finish(job, "cancelled", "Cancelled.", hint=hint)
            return
        problem = next((p for line in job["log"] if (p := self._bluetooth_problem(line))), None)
        if problem:
            msg = problem
        elif code in NO_BLUETOOTH:
            msg = (
                "Bluetooth is not available to this program. Start MoveMore from the Terminal "
                "(uv run imm-movemore) and allow Bluetooth for it."
            )
        else:
            errors = [
                e["message"]
                for line in job["log"]
                if (e := parse_event(line)) and e["event"] == "error" and e.get("message")
            ]
            msg = f"{what} failed" + (f": {errors[-1]}" if errors else ".")
        self._finish(job, "error", msg, hint=hint)

    @staticmethod
    def _stopped_hint(job: dict[str, Any]) -> str | None:
        """Only once the log was stopped (or we were stopping it) can the sensor be left idle."""
        state = {s["key"]: s["state"] for s in job["steps"]}
        if state.get("stop") in ("running", "done") and state.get("start") != "done":
            return "The sensor has stopped logging. Press Start logging when it is back in range."
        return None

    def _do_status(self, job: dict[str, Any]) -> None:
        self._step(job, "status", "running")
        payload: list[dict[str, Any]] = []

        def on_line(line: str) -> None:
            event = self._waiting(job, line)
            if event and event["event"] == "status":
                payload.append({k: v for k, v in event.items() if k != "event"})

        code = self._command(job, ["status", "--json"], on_line)
        if code != 0 or not payload:
            self._step(job, "status", "error")
            return self._failed(job, code, "Looking for the sensor")
        info = {**payload[0], "checked": time.time()}
        self.on_status(info)
        self._step(job, "status", "done")
        self._finish(job, "done", "Sensor found.", result=info)

    def _do_start(self, job: dict[str, Any]) -> None:
        self._step(job, "start", "running")
        code = self._command(
            job, ["start", "--json", "--rate", str(self.rate)], lambda ln: self._waiting(job, ln)
        )
        if code != 0:
            self._step(job, "start", "error")
            return self._failed(job, code, "Starting the log")
        self._step(job, "start", "done")
        self._finish(job, "done", "The sensor is logging. Wear it.")

    def _do_sync(self, job: dict[str, Any], restart: bool, erase: bool) -> None:
        out = self.recordings / self.folder()
        summary: dict[str, Any] = {"folder": out.name, "logs": [], "erased": None}

        # 1. stop the log (a sync needs it stopped)
        self._step(job, "stop", "running")
        self._set(job, phase="stopping", message="Stopping the log", progress=0.03)
        code = self._command(job, ["stop", "--json"], lambda ln: self._waiting(job, ln))
        if code != 0:
            self._step(job, "stop", "error")
            return self._failed(job, code, "Stopping the log")
        self._step(job, "stop", "done")

        # 2. download, save and decode (and erase, but only after the command's own check)
        self._step(job, "download", "running")
        self._set(job, phase="downloading", message="Connecting to the sensor", hint=None)

        def on_line(line: str) -> None:
            event = self._waiting(job, line) or {"event": None}
            kind = event["event"]
            if kind == "progress":
                pct, done_mb, kbs = int(event["pct"]), float(event["mb"]), float(event["kb_s"])
                total_mb = done_mb * 100 / pct if pct else None
                eta = (total_mb - done_mb) * 1024 / kbs if total_mb and kbs else None
                self._set(
                    job,
                    message="Downloading the recording",
                    hint=None,
                    progress=0.05 + 0.65 * pct / 100,
                    download={
                        "pct": pct,
                        "mb": done_mb,
                        "kb_s": kbs,
                        "total_mb": total_mb,
                        "eta_s": eta,
                    },
                )
            elif kind == "found":
                summary["on_sensor"] = {"logs": event["logs"], "new": event["new"]}
                summary["battery_pct"] = event.get("battery_pct")
                if event["new"] == 0:
                    self._set(job, message="Nothing new on the sensor")
            elif kind == "log":
                summary["logs"].append(
                    {
                        "samples": event["samples"],
                        "rate_hz": event["rate_hz"],
                        "span": event["span"],
                    }
                )
                self._set(job, message="Saved the recording")
            elif kind == "reboot":
                self._set(
                    job,
                    message="Restarting the sensor for the download",
                    hint="Tap the sensor to wake it",
                )
            elif kind == "erased":
                summary["erased"] = bool(event["erased"])

        sync_args = ["sync", "--json", "--out", str(out)] + (["--erase"] if erase else [])
        code = self._command(job, sync_args, on_line)
        if code != 0:
            self._step(job, "download", "error")
            return self._failed(job, code, "The download")
        self._step(job, "download", "done")
        if erase:
            self._step(job, "erase", "done" if summary["erased"] else "error")
        self._set(job, progress=0.72, download=None, hint=None)

        # 3. start logging again before the (slow) import, to keep the gap in the data short
        restarted = None
        if restart:
            self._step(job, "start", "running")
            self._set(job, phase="starting", message="Starting the log again", progress=0.75)
            code = self._command(
                job,
                ["start", "--json", "--rate", str(self.rate)],
                lambda ln: self._waiting(job, ln),
            )
            restarted = code == 0
            self._step(job, "start", "done" if restarted else "error")
            if not restarted:
                summary["warning"] = "The sensor did not start logging again. Start it from here."
        summary["restarted"] = restarted

        # 4. import the folder into the person's data
        self._step(job, "import", "running")
        self._set(job, phase="importing", message="Importing into MoveMore", progress=0.8)
        imp = self.imports.submit(out, self.person_name())
        while imp["state"] == "running":
            if self._cancel.is_set():
                break
            time.sleep(0.5)
            self._set(job, progress=0.8 + 0.2 * float(imp.get("progress", 0.0)))
        if imp["state"] != "done":
            self._step(job, "import", "error")
            note = (
                "Cancelled while importing."
                if imp["state"] == "running"
                else imp.get("message", "")
            )
            return self._finish(
                job,
                "error",
                f"Downloaded and saved, but the import failed: {note}".strip(),
                result=summary,
                hint="The data is safe in the recording folder. Import it from Settings.",
            )
        self._step(job, "import", "done")
        done = "Done. The recording is imported."
        if summary.get("warning"):
            done = "Done, but " + summary["warning"][0].lower() + summary["warning"][1:]
        self._finish(job, "done", done, result=summary)
