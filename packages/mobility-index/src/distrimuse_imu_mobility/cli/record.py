"""Record a Movesense for hours or days (imm-record) and list nearby sensors (imm-devices).

    imm-devices
    imm-record --serial 000123 --out recordings/week1

Leave it running on a laptop or Raspberry Pi that stays within Bluetooth range (~10 m indoors).
It reconnects automatically when you walk out of range; the gap is recorded and shows up as
non-wear in the metrics. Stop with Ctrl-C; restarting with the same --out appends to the same
recording. Upload the folder (or a zip of it) in the dashboard, or run imm-compute.

Keep the machine awake: caffeinate -i imm-record … on macOS, or a systemd service on Linux
(see docs/movesense.md).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import time
from pathlib import Path

from distrimuse_imu_mobility.constants import DEFAULT_MOVESENSE_SERIAL
from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples
from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter

log = logging.getLogger("imm-record")


async def _record(args: argparse.Namespace) -> None:
    from distrimuse_imu_mobility.devices.movesense.ble import MovesenseClient

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    writer: RecordingWriter | None = None
    counter = {"n": 0, "t": time.time()}

    def on_samples(s: TimedSamples) -> None:
        nonlocal writer
        if writer is None:
            writer = RecordingWriter(
                args.out, client.device_name or args.serial or "movesense", float(args.rate)
            )
        writer.write(s)
        counter["n"] += len(s.t_utc_us)

    async def report() -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=args.report_every)
            except TimeoutError:
                dt = time.time() - counter["t"]
                rate = counter["n"] / dt if dt else 0.0
                total = writer.info.samples if writer else 0
                hours = total / float(args.rate) / 3600
                log.info(
                    "streaming %.1f Hz | %.2f h recorded | %d gaps | → %s",
                    rate,
                    hours,
                    len(writer.info.gaps) if writer else 0,
                    args.out,
                )
                counter.update(n=0, t=time.time())

    client = MovesenseClient(serial=args.serial, address=args.address, rate_hz=args.rate)
    reporter = asyncio.create_task(report())
    try:
        await client.run(on_samples, stop)
    finally:
        reporter.cancel()
        if writer is not None:
            writer.close()
            log.info(
                "closed recording: %d samples, %d gaps", writer.info.samples, len(writer.info.gaps)
            )


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--serial",
        default=DEFAULT_MOVESENSE_SERIAL,
        help="part of the device name, e.g. the last digits 000098 (default: %(default)s)",
    )
    p.add_argument("--address", help="BLE address/UUID (skips scanning)")
    p.add_argument("--out", required=True, type=Path, help="recording folder")
    p.add_argument("--rate", type=int, default=104, choices=[26, 52, 104], help="sensor rate in Hz")
    p.add_argument("--report-every", type=float, default=60.0, help="status line period (s)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(_record(args))


def devices_main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="List nearby Movesense sensors.")
    p.add_argument("--timeout", type=float, default=6.0, help="scan duration in seconds")
    args = p.parse_args(argv)
    from distrimuse_imu_mobility.devices.movesense.ble import find_devices

    devices = asyncio.run(find_devices(args.timeout))
    if not devices:
        print("No Movesense found. Is it awake (tap it) and is Bluetooth permitted?")
    for d in devices:
        print(f"{d.name:30s} {d.address}  rssi={d.rssi}")


if __name__ == "__main__":
    main()
