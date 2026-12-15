"""Stream IMU data from a Movesense over Bluetooth LE (``bleak``; install the ``device`` extra).

    client = MovesenseClient(serial="000123")
    await client.run(on_samples=handle, stop=stop_event)   # reconnects until stop is set

Connection sequence: scan (match name containing the serial, or any "Movesense") → connect →
enable notifications → PUT /Time (host UTC) → GET /Time/Detailed (clock anchor) → subscribe
``/Meas/IMU6/104``. On disconnect it backs off (2 s → 30 s) and reconnects; the clock marks the
next packet as a session break so online detectors reset.

On macOS the terminal running this needs Bluetooth permission (System Settings → Privacy &
Security → Bluetooth). Containers on macOS cannot reach the Bluetooth adapter; run it natively.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from distrimuse_imu_mobility.constants import GRAVITY
from distrimuse_imu_mobility.devices.movesense.clock import SensorClock, TimedSamples
from distrimuse_imu_mobility.devices.movesense.gsp import (
    NOTIFY_UUID,
    PUT_UTC_REPLY_REF,
    SENSORS_PER_MODE,
    WRITE_UUID,
    ImuBatch,
    PacketAssembler,
    Ref,
    Response,
    get_time_command,
    parse_detailed_time,
    put_utc_command,
    subscribe_command,
    unsubscribe_command,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FoundDevice:
    name: str
    address: str
    rssi: int | None


def _require_bleak() -> Any:
    try:
        import bleak
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError(
            "Bluetooth support needs the 'device' extra: uv sync --extra device"
        ) from exc
    return bleak


async def find_devices(timeout: float = 5.0, serial: str | None = None) -> list[FoundDevice]:
    """Nearby Movesense sensors (optionally only those whose name contains ``serial``)."""
    bleak = _require_bleak()
    found = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
    out = []
    for dev, adv in found.values():
        name = dev.name or adv.local_name or ""
        if "movesense" not in name.lower():
            continue
        if serial and serial not in name:
            continue
        out.append(FoundDevice(name=name, address=dev.address, rssi=adv.rssi))
    return sorted(out, key=lambda d: -(d.rssi or -999))


StatusCallback = Callable[[str, dict[str, object]], None]


class MovesenseClient:
    def __init__(
        self,
        serial: str | None = None,
        address: str | None = None,
        mode: str = "IMU6",
        rate_hz: int = 104,
        on_status: StatusCallback | None = None,
    ) -> None:
        self.serial, self.address = serial, address
        self.mode, self.rate_hz = mode, rate_hz
        self.on_status = on_status or (lambda state, info: None)
        self.clock = SensorClock(rate_hz)
        self.device_name: str | None = None
        self.packets = 0
        self.connected_since: float | None = None

    def _status(self, state: str, **info: object) -> None:
        log.info("movesense %s %s", state, info)
        self.on_status(state, info)

    async def _resolve(self) -> FoundDevice:
        if self.address:
            return FoundDevice(self.serial or self.address, self.address, None)
        devices = await find_devices(timeout=5.0, serial=self.serial)
        if not devices:
            raise RuntimeError(f"no Movesense found (serial filter: {self.serial or 'any'})")
        return devices[0]

    async def run(self, on_samples: Callable[[TimedSamples], None], stop: asyncio.Event) -> None:
        """Stream until ``stop`` is set, reconnecting with exponential backoff."""
        bleak = _require_bleak()
        backoff = 2.0
        while not stop.is_set():
            try:
                self._status("scanning", serial=self.serial)
                dev = await self._resolve()
                self.device_name = dev.name
                await self._session(bleak, dev, on_samples, stop)
                backoff = 2.0
            except Exception as exc:  # BLE errors are expected in the field; keep trying
                self._status("reconnecting", error=str(exc), retry_in_s=backoff)
            if stop.is_set():
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=backoff)
            backoff = min(backoff * 2, 30.0)
        self._status("stopped")

    async def _session(
        self,
        bleak: Any,
        dev: FoundDevice,
        on_samples: Callable[[TimedSamples], None],
        stop: asyncio.Event,
    ) -> None:
        disconnected = asyncio.Event()
        loop = asyncio.get_running_loop()
        assembler = PacketAssembler(
            sensors=SENSORS_PER_MODE[self.mode],
            samples_per_packet={104: 8}.get(self.rate_hz),  # others: inferred from the packet
        )
        responses: dict[int, asyncio.Future[Response]] = {}
        self.clock.reset_continuity()

        def on_notify(_char: object, data: bytearray) -> None:
            item = assembler.feed(bytes(data))
            if isinstance(item, Response):
                fut = responses.pop(item.ref, None)
                if fut and not fut.done():
                    fut.set_result(item)
            elif isinstance(item, ImuBatch):
                self.packets += 1
                if not item.plausible():
                    return
                t_us, brk = self.clock.stamp(item.t0_ms, item.n)
                on_samples(TimedSamples(t_us, item.acc_ms2 / GRAVITY, item.gyr_dps, brk))

        async def request(
            ref: int, payload: bytes, timeout: float = 5.0, reply_ref: int | None = None
        ) -> Response:
            key = ref if reply_ref is None else reply_ref
            fut: asyncio.Future[Response] = loop.create_future()
            responses[key] = fut
            await client.write_gatt_char(WRITE_UUID, payload, response=True)
            return await asyncio.wait_for(fut, timeout)

        async with bleak.BleakClient(
            dev.address,
            disconnected_callback=lambda _c: loop.call_soon_threadsafe(disconnected.set),
        ) as client:
            self._status("connected", name=dev.name, address=dev.address)
            await client.start_notify(NOTIFY_UUID, on_notify)
            try:
                await request(
                    Ref.PUT_UTC,
                    put_utc_command(int(time.time() * 1e6)),
                    reply_ref=PUT_UTC_REPLY_REF,
                )
                resp = await request(Ref.GET_TIME, get_time_command())
                if resp.ok:
                    self.clock.anchor_detailed(parse_detailed_time(resp))
            except (TimeoutError, ValueError) as exc:  # older firmware: fall back to host clock
                self._status("clock_fallback", error=str(exc))
            ack = await request(Ref.IMU, subscribe_command(Ref.IMU, self.mode, self.rate_hz))
            if not ack.ok:
                raise RuntimeError(f"subscribe rejected with status {ack.status}")
            self.connected_since = time.time()
            self._status("streaming", name=dev.name, clock=self.clock.anchored_by)
            stop_task = asyncio.create_task(stop.wait())
            disc_task = asyncio.create_task(disconnected.wait())
            await asyncio.wait({stop_task, disc_task}, return_when=asyncio.FIRST_COMPLETED)
            for t in (stop_task, disc_task):
                t.cancel()
            if stop.is_set() and client.is_connected:
                with contextlib.suppress(Exception):  # best effort on shutdown
                    await client.write_gatt_char(
                        WRITE_UUID, unsubscribe_command(Ref.IMU), response=True
                    )
        if not stop.is_set():
            raise RuntimeError("device disconnected")
