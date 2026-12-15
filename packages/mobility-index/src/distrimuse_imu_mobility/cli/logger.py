"""Wear a Movesense Flash for days, read it out later (imm-logger).

    imm-logger start --rate 26                    # configure + start logging, then walk away
    imm-logger status                             # state, battery, logs stored on the sensor
    imm-logger stop                               # stop the current log
    imm-logger sync --out recordings/week1        # download new logs into a recording folder
    imm-logger sync --out recordings/week1 --erase   # …and free the sensor's memory afterwards

The sensor logs acceleration only, on its own flash, with no radio link: no laptop or phone has to
stay nearby. Memory holds roughly 3 days at 26 Hz (≈15 bytes per sample); sync before then.
Recordings made this way load like imm-record ones (dashboard Upload, imm-compute file).

A fresh sensor wakes only when tapped. After a reboot (sync may need one: the sensor serves one
download per boot) it goes silent again; the commands wait for you to tap it.

With --json, status, start, stop and sync print one JSON object per line instead of text, each
with an "event" key (waiting, status, logging, stopped, found, progress, reboot, log, erased,
done, error), for programs such as the MoveMore sensor page.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from distrimuse_imu_mobility.constants import DEFAULT_MOVESENSE_SERIAL
from distrimuse_imu_mobility.devices.movesense.gsp import LogEntry
from distrimuse_imu_mobility.devices.movesense.logger import (
    LogBusy,
    LoggerError,
    MovesenseLogger,
)
from distrimuse_imu_mobility.devices.movesense.logsync import (
    Ledger,
    describe_span,
    import_acc_log,
    log_key,
    save_raw,
)
from distrimuse_imu_mobility.devices.movesense.sbem import parse_acc_log

RATES = (13, 26, 52)  # the logger records acceleration at these sensor rates


def _say(text: str) -> None:
    print(text, flush=True)


def _emit(args: argparse.Namespace, event: str, text: str | None, **fields: Any) -> None:
    """One line of output: ``text`` for people, or a JSON event with ``--json``."""
    if getattr(args, "json", False):
        _say(json.dumps({"event": event, **fields}))
    elif text is not None:
        _say(text)


def _waiting_printer(args: argparse.Namespace) -> Callable[[str, dict[str, Any]], None]:
    last = {"t": -99}

    def on_status(state: str, info: dict[str, Any]) -> None:
        if state == "waiting" and info["elapsed_s"] - last["t"] >= 10:
            last["t"] = info["elapsed_s"]
            _emit(
                args,
                "waiting",
                f"  waiting for the sensor ({info['elapsed_s']} s): tap it to wake it… "
                f"[{info['reason']}]",
                elapsed_s=info["elapsed_s"],
                reason=str(info["reason"]),
            )

    return on_status


async def _connect(args: argparse.Namespace, wait_s: float | None = None) -> MovesenseLogger:
    return await MovesenseLogger.connect(
        serial=args.serial,
        address=args.address,
        wait_s=args.wait if wait_s is None else wait_s,
        on_status=_waiting_printer(args),
    )


def _kb(n: int) -> str:
    return f"{n / 1024:.0f} kB"


def _entry_line(e: LogEntry) -> str:
    return f"  log {e.id}: {_kb(e.size)}, last written {e.last_modified} (sensor UTC s)"


def _entry_json(e: LogEntry) -> dict[str, int]:
    return {"id": e.id, "size_kb": round(e.size / 1024), "modified": e.last_modified}


async def _status(args: argparse.Namespace) -> int:
    async with await _connect(args) as dev:
        if args.json:
            batt = await dev.battery()
            entries = await dev.entries()
            _emit(
                args,
                "status",
                None,
                name=dev.name,
                state=await dev.state(),
                battery_pct=batt[0] if batt else None,
                battery_mv=batt[1] if batt else None,
                logs=[_entry_json(e) for e in entries],
            )
            return 0
        _say(f"{dev.name}")
        _say(f"  logger: {await dev.state()}")
        batt = await dev.battery()
        if batt:
            _say(f"  battery: {batt[0]} % ({batt[1]} mV)")
        entries = await dev.entries()
        _say(f"  {len(entries)} log(s) on the sensor" + (":" if entries else ""))
        for e in entries:
            _say(_entry_line(e))
    return 0


async def _start(args: argparse.Namespace) -> int:
    async with await _connect(args) as dev:
        if await dev.state() == "logging":
            _emit(
                args,
                "logging",
                "The sensor is already logging. Use `imm-logger stop` to end the current log.",
                name=dev.name,
                already=True,
            )
            return 0
        entries = await dev.entries()
        if entries and not args.json:
            total = sum(e.size for e in entries)
            _say(
                f"Note: {len(entries)} earlier log(s) ({_kb(total)}) are still on the sensor. If "
                "the new recording is appended to the same log, the next sync downloads all of "
                "it again (≈ 11 min per 29 MB). `imm-logger sync --erase` first avoids that."
            )
        await dev.configure([f"/Meas/Acc/{args.rate}"])
        await dev.start()
        state = await dev.state()
        if state != "logging":
            raise LoggerError(f"the sensor did not start logging (state: {state})")
        batt = await dev.battery()
        _emit(
            args,
            "logging",
            f"Logging acceleration at {args.rate} Hz on {dev.name}"
            + (f" (battery {batt[0]} %)" if batt else "")
            + ". Wear it; `imm-logger sync` reads it out later.",
            name=dev.name,
            already=False,
            rate_hz=args.rate,
            battery_pct=batt[0] if batt else None,
        )
    return 0


async def _stop(args: argparse.Namespace) -> int:
    async with await _connect(args) as dev:
        was_logging = await dev.state() == "logging"
        if was_logging:
            await dev.stop()
        entries = await dev.entries()
        _emit(
            args,
            "stopped",
            "Stopped logging." if was_logging else "The sensor is not logging.",
            was_logging=was_logging,
            logs=[_entry_json(e) for e in entries],
        )
        if not args.json:
            for e in entries:
                _say(_entry_line(e))
    return 0


async def _erase(args: argparse.Namespace) -> int:
    async with await _connect(args) as dev:
        entries = await dev.entries()
        if not args.yes:
            answer = input(
                f"Erase {len(entries)} log(s) ({_kb(sum(e.size for e in entries))}) from "
                f"{dev.name}? This cannot be undone. Type 'yes': "
            )
            if answer.strip().lower() != "yes":
                _say("Cancelled.")
                return 1
        await dev.erase()
        _say("Sensor memory erased.")
    return 0


class _Sync:
    """One sync run; holds the connection so it can be re-established after a reboot."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.dev: MovesenseLogger | None = None

    async def fetch(self, entry: LogEntry) -> bytes:
        assert self.dev is not None

        started = time.monotonic()
        shown = {"pct": -1}

        def progress(done: int, total: int) -> None:
            pct = done * 100 // max(total, 1)
            if pct != shown["pct"]:  # flush: a buffered \r line shows stale progress
                shown["pct"] = pct
                rate = done / 1024 / max(time.monotonic() - started, 1e-6)
                mb = done / 1048576
                text = f"  downloading log {entry.id}: {pct} % ({mb:.1f} MB, {rate:.0f} kB/s)"
                if self.args.json:
                    _emit(self.args, "progress", None, log=entry.id, pct=pct, mb=mb, kb_s=rate)
                elif sys.stdout.isatty():  # overwrite one line in a terminal, a line otherwise
                    print("\r" + text, end="", flush=True)
                else:
                    print(text, flush=True)

        try:
            raw = await self.dev.fetch(entry, progress)
        except LogBusy:
            _emit(
                self.args,
                "reboot",
                f"\n  the sensor allows one download per boot: rebooting it. "
                f"Tap it to wake it when it goes quiet (waiting up to {self.args.wait_reboot} s)…",
                wait_s=self.args.wait_reboot,
            )
            await self.dev.reboot()
            await asyncio.sleep(2.0)
            self.dev = await _connect(self.args, self.args.wait_reboot)
            raw = await self.dev.fetch(entry, progress)
        secs = time.monotonic() - started
        if not self.args.json:
            mb, kbs = len(raw) / 1048576, len(raw) / 1024 / secs
            print(f"\n  {mb:.1f} MB in {secs:.0f} s ({kbs:.0f} kB/s)")
        return raw

    async def run(self) -> int:
        args = self.args
        out: Path = args.out
        self.dev = await _connect(args)
        try:
            if await self.dev.state() == "logging":
                _emit(
                    args,
                    "error",
                    "The sensor is still logging. Run `imm-logger stop` first, then sync.",
                    message="the sensor is still logging; stop it first",
                )
                return 2
            batt = await self.dev.battery()
            entries = await self.dev.entries()
            serial = (self.dev.name.split()[-1]) if self.dev.name else "movesense"
            ledger = Ledger.load(out)
            todo = [e for e in entries if log_key(serial, e) not in ledger]
            _emit(
                args,
                "found",
                f"{self.dev.name}: {len(entries)} log(s) on the sensor, {len(todo)} new"
                + (f", battery {batt[0]} %" if batt else ""),
                name=self.dev.name,
                logs=len(entries),
                new=len(todo),
                battery_pct=batt[0] if batt else None,
            )
            for e in todo:
                raw = await self.fetch(e)
                raw_path = save_raw(out, serial, e, raw)
                log = parse_acc_log(raw)
                if log.truncated:
                    raise LoggerError(f"log {e.id} decoded as truncated; kept raw at {raw_path}")
                n = import_acc_log(log, out, self.dev.name)
                ledger.add(
                    log_key(serial, e),
                    samples=n,
                    rate_hz=round(log.rate_hz, 3),
                    raw=str(raw_path.relative_to(out)),
                )
                span = describe_span(log)
                _emit(
                    args,
                    "log",
                    f"  log {e.id}: {n} samples at {log.rate_hz:.2f} Hz, {span}"
                    + (f", {len(log.gaps)} gap(s)" if log.gaps else "")
                    + (
                        f" (not decoded: {', '.join(log.skipped_paths)})"
                        if log.skipped_paths
                        else ""
                    ),
                    log=e.id,
                    samples=n,
                    rate_hz=round(log.rate_hz, 3),
                    span=span,
                    gaps=len(log.gaps),
                    skipped_paths=list(log.skipped_paths),
                )
            if args.erase:
                if all(log_key(serial, e) in ledger for e in entries):
                    await self.dev.erase()
                    _emit(
                        args,
                        "erased",
                        "All logs are imported and verified; sensor memory erased.",
                        erased=True,
                    )
                else:
                    _emit(
                        args,
                        "erased",
                        "Not erasing: some logs on the sensor are not imported.",
                        erased=False,
                    )
            _emit(args, "done", f"Recording: {out}", folder=str(out))
            return 0
        finally:
            if self.dev:
                await self.dev.close()


async def _sync(args: argparse.Namespace) -> int:
    return await _Sync(args).run()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--serial",
        default=DEFAULT_MOVESENSE_SERIAL,
        help="part of the device name (default: %(default)s)",
    )
    p.add_argument("--address", help="BLE address/UUID (skips scanning)")
    p.add_argument(
        "--wait", type=float, default=30.0, help="seconds to wait for the sensor to appear"
    )
    json_out = argparse.ArgumentParser(add_help=False)
    json_out.add_argument("--json", action="store_true", help="print JSON events, one per line")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "status", parents=[json_out], help="logger state, battery and the logs on the sensor"
    )
    sp = sub.add_parser("start", parents=[json_out], help="configure and start on-device logging")
    sp.add_argument("--rate", type=int, default=26, choices=RATES, help="sensor rate in Hz")
    sub.add_parser("stop", parents=[json_out], help="stop the current log")
    sp = sub.add_parser(
        "sync", parents=[json_out], help="download new logs into a recording folder"
    )
    sp.add_argument("--out", required=True, type=Path, help="recording folder (created/appended)")
    sp.add_argument(
        "--erase", action="store_true", help="free the sensor's memory once everything is imported"
    )
    sp.add_argument(
        "--wait-reboot", type=float, default=180.0, help="seconds to wait for a tap after a reboot"
    )
    sp = sub.add_parser("erase", help="erase every log on the sensor")
    sp.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = p.parse_args(argv)

    handlers = {
        "status": _status,
        "start": _start,
        "stop": _stop,
        "sync": _sync,
        "erase": _erase,
    }
    try:
        sys.exit(asyncio.run(handlers[args.command](args)))
    except (LoggerError, ValueError) as exc:
        _emit(args, "error", f"error: {exc}", message=str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
