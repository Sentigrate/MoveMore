"""Control the on-device logger of a Movesense Flash over Bluetooth LE (``imm-logger``).

    async with MovesenseLogger.connect(serial="000123", wait_s=60) as dev:
        await dev.configure(["/Meas/Acc/26"])
        await dev.start()
        ...
        raw = await dev.fetch(entry)          # SBEM bytes, decode with ``sbem.parse_acc_log``

The sensor records on its own flash with no radio link, so it can be worn for days and read out
later. Quirks of the Flash firmware that shape this code (all seen on firmware "Default Firmware
1.0.1", 2026-10-15):

* The sensor serves one ``FETCH_LOG`` per boot. A second one is acknowledged and then delivers an
  empty log (the first after a failed one answers 409). :class:`LogBusy` signals both; the caller
  reboots the sensor and retries.
* A reboot leaves the sensor silent until it is physically tapped, so :meth:`connect` can wait
  for it, calling ``on_status("waiting", ...)`` so the CLI can ask the user to wake it.
* A sensor that already has a connection (phone app, another process) does not advertise.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import Any

from distrimuse_imu_mobility.devices.movesense.ble import _require_bleak, find_devices
from distrimuse_imu_mobility.devices.movesense.gsp import (
    DATALOGGER_STATES,
    NOTIFY_UUID,
    PUT_UTC_REPLY_REF,
    STATUS_OK,
    WRITE_UUID,
    LogEntry,
    PacketType,
    Ref,
    Response,
    clear_logbook_command,
    datalogger_config_command,
    datalogger_state_command,
    fetch_log_command,
    get_resource_command,
    parse_energy,
    parse_log_chunk,
    parse_logbook_entries,
    parse_response,
    put_utc_command,
    reboot_command,
)

log = logging.getLogger(__name__)

StatusCallback = Callable[[str, dict[str, Any]], None]


def _why(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}".rstrip(": ")


class LoggerError(RuntimeError):
    """The sensor refused or failed a logger command."""


class LogBusy(LoggerError):
    """This boot already served a download: ``FETCH_LOG`` answers 409, or 200 with an empty log.

    Reboot the sensor and retry."""


class MovesenseLogger:
    def __init__(self, client: Any, name: str, on_status: StatusCallback | None = None) -> None:
        self._client = client
        self.name = name
        self._on_status = on_status or (lambda state, info: None)
        self._responses: dict[int, asyncio.Future[Response]] = {}
        self._chunks: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue()

    # --- connection ---------------------------------------------------------------------------
    @classmethod
    async def connect(
        cls,
        serial: str | None = None,
        address: str | None = None,
        wait_s: float = 30.0,
        on_status: StatusCallback | None = None,
    ) -> MovesenseLogger:
        """Find the sensor (waiting up to ``wait_s`` for it to wake), connect, set its UTC clock."""
        bleak = _require_bleak()
        notify = on_status or (lambda state, info: None)
        deadline = time.monotonic() + wait_s
        started = time.monotonic()
        while True:
            try:
                if address:
                    target, name = address, serial or address
                else:
                    found = await find_devices(timeout=4.0, serial=serial)
                    if not found:
                        raise LoggerError(f"no Movesense found (serial filter: {serial or 'any'})")
                    target, name = found[0].address, found[0].name
                return await cls._open(bleak, target, name, notify)
            except Exception as exc:
                if time.monotonic() >= deadline:
                    raise LoggerError(
                        f"could not connect within {wait_s:.0f} s ({_why(exc)}). Tap the sensor so "
                        "the LED blinks, and make sure no phone app or other process is connected."
                    ) from exc
                notify(
                    "waiting",
                    {"elapsed_s": round(time.monotonic() - started), "reason": _why(exc)},
                )
                await asyncio.sleep(1.0)

    @classmethod
    async def _open(
        cls, bleak: Any, target: str, name: str, on_status: StatusCallback
    ) -> MovesenseLogger:
        client = bleak.BleakClient(target)
        await client.connect()
        self = cls(client, name, on_status)
        try:
            await client.start_notify(NOTIFY_UUID, self._on_notify)
            await self._request(
                put_utc_command(int(time.time() * 1e6)), Ref.PUT_UTC, reply_ref=PUT_UTC_REPLY_REF
            )
        except BaseException:
            with contextlib.suppress(Exception):
                await client.disconnect()
            raise
        on_status("connected", {"name": name})
        return self

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self._client.disconnect()

    async def __aenter__(self) -> MovesenseLogger:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # --- plumbing -----------------------------------------------------------------------------
    def _on_notify(self, _char: object, raw: bytearray) -> None:
        data = bytes(raw)
        if not data:
            return
        if data[0] == PacketType.RESPONSE:
            try:
                resp = parse_response(data)
            except ValueError:
                return
            fut = self._responses.pop(resp.ref, None)
            if fut is None and len(self._responses) == 1:
                # one request in flight and this firmware answered under another id (PUT_UTC and
                # the logger's PUT commands do): it can only be the reply to that request
                key = next(iter(self._responses))
                log.debug("response ref %d answers pending request %d", resp.ref, key)
                fut = self._responses.pop(key)
            if fut and not fut.done():
                fut.set_result(resp)
        elif data[0] in (PacketType.DATA, PacketType.DATA_PART2):
            with contextlib.suppress(ValueError):
                self._chunks.put_nowait(parse_log_chunk(data))

    async def _request(
        self, payload: bytes, ref: int, timeout: float = 10.0, reply_ref: int | None = None
    ) -> Response:
        """Send a command and wait for its response (``reply_ref``: the id it answers with)."""
        key = ref if reply_ref is None else reply_ref
        fut: asyncio.Future[Response] = asyncio.get_running_loop().create_future()
        self._responses[key] = fut
        await self._client.write_gatt_char(WRITE_UUID, payload, response=True)
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._responses.pop(key, None)

    async def _ok(self, payload: bytes, ref: int, what: str) -> Response:
        resp = await self._request(payload, ref)
        if resp.status != STATUS_OK:
            raise LoggerError(f"{what} failed with status {resp.status}")
        return resp

    # --- queries ------------------------------------------------------------------------------
    async def state(self) -> str:
        """``"ready"``, ``"logging"`` or ``"unknown"``."""
        resp = await self._ok(
            get_resource_command("/Mem/DataLogger/State", Ref.GET_RESOURCE),
            Ref.GET_RESOURCE,
            "reading the logger state",
        )
        return DATALOGGER_STATES.get(resp.payload[0], "unknown")

    async def battery(self) -> tuple[int, int] | None:
        """(percent, millivolts), or None if the sensor does not report it."""
        try:
            resp = await self._request(
                get_resource_command("/System/Energy", Ref.GET_RESOURCE), Ref.GET_RESOURCE
            )
        except TimeoutError, LoggerError:
            return None
        return parse_energy(resp.payload) if resp.status == STATUS_OK else None

    async def entries(self) -> list[LogEntry]:
        resp = await self._ok(
            get_resource_command("/Mem/Logbook/entries", Ref.LOG_ENTRIES),
            Ref.LOG_ENTRIES,
            "reading the logbook",
        )
        return parse_logbook_entries(resp.payload)

    # --- control ------------------------------------------------------------------------------
    async def configure(self, paths: list[str]) -> None:
        await self._ok(datalogger_config_command(paths), Ref.LOG_CONFIG, "configuring the logger")

    async def start(self) -> None:
        await self._ok(datalogger_state_command(True), Ref.LOG_STATE, "starting the log")

    async def stop(self) -> None:
        await self._ok(datalogger_state_command(False), Ref.LOG_STATE, "stopping the log")

    async def erase(self) -> None:
        """Erase every log on the sensor (irreversible)."""
        await self._ok(clear_logbook_command(), Ref.LOG_CLEAR, "erasing the logbook")

    async def reboot(self) -> None:
        """Restart the sensor. It disconnects and stays silent until tapped."""
        with contextlib.suppress(Exception):  # the sensor drops the link while answering
            await self._request(reboot_command(), Ref.SYSTEM_MODE, timeout=3.0)
        await self.close()

    # --- download -----------------------------------------------------------------------------
    async def fetch(
        self,
        entry: LogEntry,
        progress: Callable[[int, int], None] | None = None,
        idle_timeout: float = 30.0,
    ) -> bytes:
        """Download one log. Raises :class:`LogBusy` on 409; checks the size against the logbook."""
        while not self._chunks.empty():
            self._chunks.get_nowait()
        resp = await self._request(fetch_log_command(entry.id), Ref.LOG_FETCH)
        if resp.status == 409:
            raise LogBusy("the sensor refused the download (409): reboot it and retry")
        if resp.status != STATUS_OK:
            raise LoggerError(f"fetching log {entry.id} failed with status {resp.status}")
        buf = bytearray(entry.size)
        received = end = 0
        while True:
            try:
                offset, payload = await asyncio.wait_for(self._chunks.get(), idle_timeout)
            except TimeoutError as exc:
                raise LoggerError(
                    f"download stalled at {received}/{entry.size} bytes (no data for "
                    f"{idle_timeout:.0f} s)"
                ) from exc
            if not payload:  # an empty chunk marks the end of the log
                break
            if offset + len(payload) > len(buf):
                buf.extend(bytes(offset + len(payload) - len(buf)))
            buf[offset : offset + len(payload)] = payload
            received += len(payload)
            end = max(end, offset + len(payload))
            if progress:
                progress(end, entry.size)
        if end == 0 and entry.size > 0:
            # a second download on the same boot is acknowledged (200) but delivers nothing
            raise LogBusy("the sensor delivered an empty log: it needs a reboot between downloads")
        if end != entry.size:
            raise LoggerError(
                f"log {entry.id}: received {end} bytes but the logbook says {entry.size}"
            )
        return bytes(buf)
