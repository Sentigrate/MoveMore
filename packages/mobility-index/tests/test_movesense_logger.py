"""On-device logging: protocol bytes, logbook/fetch parsing, and SBEM decoding of a real log.

``fixtures/movesense_flash_acc26.sbem`` is a 5-minute acceleration log (26 Hz) fetched from a
Movesense Flash on 2026-10-15; its values were cross-checked against Movesense's own ``sbem2json``.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from distrimuse_imu_mobility.devices.movesense.gsp import (
    LogEntry,
    clear_logbook_command,
    datalogger_config_command,
    datalogger_state_command,
    fetch_log_command,
    get_resource_command,
    parse_energy,
    parse_log_chunk,
    parse_logbook_entries,
    reboot_command,
)
from distrimuse_imu_mobility.devices.movesense.sbem import MAGIC, _chunks, parse_acc_log

FIXTURE = Path(__file__).parent / "fixtures" / "movesense_flash_acc26.sbem"


def test_logger_command_bytes() -> None:
    assert datalogger_config_command(["/Meas/Acc/26"]) == (
        bytes([6, 102]) + b"/Meas/Acc/26\0/Time/Detailed\0"
    )
    # /Time/Detailed is not added twice
    assert datalogger_config_command(["/Meas/Acc/26", "/Time/Detailed"]).count(b"/Time") == 1
    assert datalogger_state_command(True) == bytes([9, 103, 3])
    assert datalogger_state_command(False) == bytes([9, 103, 2])
    assert fetch_log_command(1) == bytes([3, 101]) + struct.pack("<I", 1)
    assert clear_logbook_command() == bytes([5, 106])
    assert reboot_command() == bytes([7, 107, 5])
    assert get_resource_command("/Mem/Logbook/entries", 109) == bytes([4, 109]) + (
        b"/Mem/Logbook/entries\0"
    )


def test_logbook_entries_from_real_response() -> None:
    # payload of the real "GET /Mem/Logbook/entries" response (after the 4-byte response header)
    payload = bytes.fromhex("01010000009c9cd06ad815020000000000")
    assert parse_logbook_entries(payload) == [LogEntry(1, 1792056476, 136664)]
    assert parse_logbook_entries(b"\x00") == []


def test_log_chunk_and_energy() -> None:
    note = bytes([2, 101]) + struct.pack("<I", 4096) + b"abc"
    assert parse_log_chunk(note) == (4096, b"abc")
    assert parse_log_chunk(bytes([3, 101]) + struct.pack("<I", 7)) == (7, b"")  # end of log
    with pytest.raises(ValueError):
        parse_log_chunk(bytes([1, 101, 200, 0, 0, 0]))
    assert parse_energy(bytes([87]) + struct.pack("<H", 2950) + b"\x05") == (87, 2950)
    assert parse_energy(b"") is None


def test_real_log_decodes_to_known_samples() -> None:
    log = parse_acc_log(FIXTURE.read_bytes())
    assert log.n == 9072 and not log.truncated and not log.gaps and not log.skipped_paths
    # first two samples, as decoded independently by Movesense's sbem2json (m/s²)
    np.testing.assert_allclose(
        log.acc_ms2[:2],
        [
            [-0.6221560835838318, -1.5721405744552612, 10.028677940368652],
            [-0.5360113978385925, -1.2802058458328247, 9.56684684753418],
        ],
    )
    assert log.t_utc_us[0] == 1792056139795000  # 2026-10-15 09:22:19.795 UTC
    assert log.rate_hz == pytest.approx(26.95, abs=0.05)  # the "26 Hz" setting runs at ≈26.95
    assert (np.diff(log.t_utc_us) > 0).all()
    assert (log.t_utc_us[-1] - log.t_utc_us[0]) / 1e6 == pytest.approx(336.6, abs=0.1)
    assert np.linalg.norm(log.acc_ms2, axis=1).mean() / 9.81 == pytest.approx(1.05, abs=0.02)


def test_truncated_download_keeps_the_complete_part() -> None:
    data = FIXTURE.read_bytes()
    log = parse_acc_log(data[: len(data) - 7])
    assert log.truncated and 9000 < log.n < 9072


def _rebuild(keep) -> bytes:
    """Re-emit the fixture's chunks (all ids/lengths fit one byte) keeping only ``keep(i, id)``."""
    out = bytearray(MAGIC)
    for i, (chunk_id, payload) in enumerate(_chunks(FIXTURE.read_bytes())):
        if chunk_id is not None and keep(i, chunk_id):
            out += bytes([chunk_id, len(payload)]) + payload
    return bytes(out)


def test_missing_packets_are_reported_as_a_gap() -> None:
    log = parse_acc_log(_rebuild(lambda i, cid: not (3000 <= i < 3400 and cid != 0)))
    assert len(log.gaps) == 1
    start, end = log.gaps[0]
    assert (end - start) / 1e6 > 5  # ≈400 packets × 74 ms ≈ 30 s
    assert log.n < 9072


def test_relative_clock_wrap_keeps_utc_times() -> None:
    """Shift every 32-bit relative time so the sensor clock wraps 100 s into the log."""
    data = FIXTURE.read_bytes()
    chunks = list(_chunks(data))
    first = next(struct.unpack_from("<I", p)[0] for cid, p in chunks if cid == 64)
    shift = 2**32 - first - 100_000
    out = bytearray(MAGIC)
    wrapped = 0
    for chunk_id, payload in chunks:
        assert chunk_id is not None
        if chunk_id in (64, 107):  # MeasAcc packets and TimeDetailed anchors start with <I rel
            rel = (struct.unpack_from("<I", payload)[0] + shift) % 2**32
            wrapped += rel < 2**31
            payload = struct.pack("<I", rel) + payload[4:]
        out += bytes([chunk_id, len(payload)]) + payload
    assert wrapped > 0
    original, shifted = parse_acc_log(data), parse_acc_log(bytes(out))
    np.testing.assert_array_equal(shifted.t_utc_us, original.t_utc_us)
    assert not shifted.gaps


def test_rejects_garbage_and_logs_without_a_clock_anchor() -> None:
    with pytest.raises(ValueError, match="SBEM"):
        parse_acc_log(b"hello world, not sbem")
    # drop the TimeDetailed chunks (ids 0x11 relativeTime / 0x38 utcTime and their group)
    with pytest.raises(ValueError, match="anchor"):
        parse_acc_log(_rebuild(lambda i, cid: (cid not in (17, 56) and cid < 0x43) or cid == 0))


# --- import into a recording folder ------------------------------------------------------------


def test_import_into_recording_roundtrip_and_ledger(tmp_path: Path) -> None:
    from distrimuse_imu_mobility.devices.movesense.logsync import (
        Ledger,
        import_acc_log,
        log_key,
        save_raw,
    )
    from distrimuse_imu_mobility.devices.movesense.recording import (
        read_recording,
        read_recording_frame,
    )

    raw = FIXTURE.read_bytes()
    log = parse_acc_log(raw)
    entry = LogEntry(1, 1792056476, len(raw))
    assert import_acc_log(log, tmp_path, "Movesense 000000000123") == 9072
    frame, info = read_recording_frame(tmp_path)
    assert len(frame) == 9072 and info.clock == "sensor_utc_flash_log"
    assert info.sample_rate_hz == pytest.approx(26.949)
    np.testing.assert_allclose(  # stored in g
        frame[["acc_x", "acc_y", "acc_z"]].to_numpy()[0],
        log.acc_ms2[0] / 9.81,
        rtol=1e-5,
    )
    assert frame["gyr_x"].isna().all()  # acceleration-only log
    rec = read_recording(tmp_path)  # loads as an AccelRecording for the pipeline
    assert len(rec.data) == 9072

    ledger = Ledger.load(tmp_path)
    key = log_key("000000000123", entry)
    assert key not in ledger
    ledger.add(key, samples=9072)
    assert key in Ledger.load(tmp_path)  # persisted
    # a different log id / erased-and-restarted sensor never collides
    assert log_key("000000000123", LogEntry(1, 1792999999, len(raw))) not in ledger
    assert save_raw(tmp_path, "000000000123", entry, raw).read_bytes() == raw


def test_importing_twice_does_not_duplicate_samples(tmp_path: Path) -> None:
    from distrimuse_imu_mobility.devices.movesense.logsync import import_acc_log
    from distrimuse_imu_mobility.devices.movesense.recording import read_recording_frame

    log = parse_acc_log(FIXTURE.read_bytes())
    import_acc_log(log, tmp_path, "dev")
    import_acc_log(log, tmp_path, "dev")  # same timestamps → dropped as duplicates on read
    assert len(read_recording_frame(tmp_path)[0]) == 9072


def test_mixing_sampling_rates_in_one_recording_is_refused(tmp_path: Path) -> None:
    from distrimuse_imu_mobility.devices.movesense.logsync import import_acc_log
    from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter

    RecordingWriter(tmp_path, "dev", 104.0).close()  # e.g. an imm-record session
    with pytest.raises(ValueError, match="separate recording folder"):
        import_acc_log(parse_acc_log(FIXTURE.read_bytes()), tmp_path, "dev")


# --- the Bluetooth client, against a fake sensor ----------------------------------------------


class _FakeSensor:
    """Answers GSP writes like a Flash sensor: scripted responses + a log to download."""

    def __init__(
        self,
        log_bytes: bytes,
        busy_first: bool = False,
        chunk: int = 150,
        empty_second: bool = False,
    ) -> None:
        self.log_bytes, self.busy, self.chunk = log_bytes, busy_first, chunk
        self.empty_second, self.fetches = empty_second, 0
        self.notify = None
        self.writes: list[bytes] = []
        self.disconnected = False

    async def start_notify(self, _uuid: str, cb) -> None:
        self.notify = cb

    async def disconnect(self) -> None:
        self.disconnected = True

    def _resp(self, ref: int, status: int, payload: bytes = b"") -> None:
        self.notify(None, bytearray(bytes([1, ref]) + struct.pack("<H", status) + payload))

    async def write_gatt_char(self, _uuid: str, data: bytes, response: bool = True) -> None:
        self.writes.append(bytes(data))
        cmd, ref = data[0], data[1]
        if cmd == 3:  # FETCH_LOG
            if self.busy:
                self.busy = False
                return self._resp(ref, 409)
            self._resp(ref, 200)
            self.fetches += 1
            lb = self.log_bytes if not (self.empty_second and self.fetches > 1) else b""
            for off in range(0, len(lb), self.chunk):  # alternate DATA / DATA_PART2 like the sensor
                kind = 2 if (off // self.chunk) % 2 == 0 else 3
                self.notify(
                    None,
                    bytearray(
                        bytes([kind, ref]) + struct.pack("<I", off) + lb[off : off + self.chunk]
                    ),
                )
            self.notify(None, bytearray(bytes([2, ref]) + struct.pack("<I", len(lb))))  # end marker
        elif cmd == 4 and b"entries" in data:
            entry = struct.pack("<IIQ", 1, 1792056476, len(self.log_bytes))
            self._resp(ref, 200, b"\x01" + entry)
        elif cmd == 4 and b"DataLogger/State" in data:
            self._resp(ref, 200, bytes([2]))
        elif cmd == 4 and b"Energy" in data:
            self._resp(ref, 200, bytes([91]) + struct.pack("<H", 2980) + b"\x03")
        else:
            self._resp(ref, 200)


def _logger(fake: _FakeSensor):
    from distrimuse_imu_mobility.devices.movesense.logger import MovesenseLogger

    return MovesenseLogger(fake, "Movesense 000000000123")


def test_logger_reads_state_battery_entries_and_downloads_a_log() -> None:
    import asyncio

    raw = FIXTURE.read_bytes()
    fake = _FakeSensor(raw)
    dev = _logger(fake)
    fake.notify = dev._on_notify

    async def run() -> tuple[str, tuple[int, int] | None, list[LogEntry], bytes, list[int]]:
        seen: list[int] = []
        entries = await dev.entries()
        data = await dev.fetch(entries[0], lambda done, total: seen.append(done))
        return await dev.state(), await dev.battery(), entries, data, seen

    state, battery, entries, data, seen = asyncio.run(run())
    assert (state, battery) == ("ready", (91, 2980))
    assert entries == [LogEntry(1, 1792056476, len(raw))]
    assert data == raw and seen[-1] == len(raw)
    assert parse_acc_log(data).n == 9072


def test_fetch_reports_a_busy_sensor_and_a_short_download() -> None:
    import asyncio

    from distrimuse_imu_mobility.devices.movesense.logger import LogBusy, LoggerError

    raw = FIXTURE.read_bytes()
    fake = _FakeSensor(raw, busy_first=True)
    dev = _logger(fake)
    fake.notify = dev._on_notify
    entry = LogEntry(1, 1, len(raw))
    with pytest.raises(LogBusy):
        asyncio.run(dev.fetch(entry))
    assert asyncio.run(dev.fetch(entry)) == raw  # the retry succeeds

    with pytest.raises(LoggerError, match="logbook says"):  # sensor delivered fewer bytes
        asyncio.run(dev.fetch(LogEntry(1, 1, len(raw) + 50)))


def test_second_import_records_the_time_in_between_as_a_gap(tmp_path: Path) -> None:
    from dataclasses import replace

    from distrimuse_imu_mobility.devices.movesense.logsync import import_acc_log
    from distrimuse_imu_mobility.devices.movesense.recording import read_recording_frame

    log = parse_acc_log(FIXTURE.read_bytes())
    later = replace(log, t_utc_us=log.t_utc_us + int(32 * 60 * 1e6))  # a log 32 min after
    import_acc_log(log, tmp_path, "dev")
    assert read_recording_frame(tmp_path)[1].gaps == []
    import_acc_log(later, tmp_path, "dev")  # a new writer resumes the folder
    info = read_recording_frame(tmp_path)[1]
    assert len(info.gaps) == 1
    assert info.samples == 2 * log.n


def test_responses_under_another_ref_still_answer_the_lone_request() -> None:
    """The Flash firmware answers PUT_UTC (and the logger's PUT commands) under another ref id."""
    import asyncio

    fake = _FakeSensor(b"")
    dev = _logger(fake)
    fake.notify = dev._on_notify
    plain = fake.write_gatt_char

    async def odd(_uuid: str, data: bytes, response: bool = True) -> None:
        if data[0] in (6, 9):  # config / state PUT: reply carries ref 0, not the one sent
            fake.writes.append(bytes(data))
            return fake._resp(0, 200)
        await plain(_uuid, data, response)

    fake.write_gatt_char = odd  # type: ignore[method-assign]

    async def run() -> None:
        await dev.configure(["/Meas/Acc/26"])
        await dev.start()
        await dev.stop()

    asyncio.run(run())  # would time out without the lone-request fallback
    assert [w[0] for w in fake.writes] == [6, 9, 9]


def test_second_download_on_one_boot_is_reported_busy() -> None:
    """Seen on the sensor: the 2nd FETCH_LOG answers 200 but delivers an empty log."""
    import asyncio

    from distrimuse_imu_mobility.devices.movesense.logger import LogBusy

    raw = FIXTURE.read_bytes()
    fake = _FakeSensor(raw, empty_second=True)
    dev = _logger(fake)
    fake.notify = dev._on_notify
    entry = LogEntry(1, 1, len(raw))
    assert asyncio.run(dev.fetch(entry)) == raw
    with pytest.raises(LogBusy):
        asyncio.run(dev.fetch(entry))


def test_a_log_that_grew_replaces_its_earlier_import(tmp_path: Path) -> None:
    """The sensor's log keeps growing across stop/start: syncing again must not double the data."""
    from dataclasses import replace

    from distrimuse_imu_mobility.devices.movesense.logsync import import_acc_log
    from distrimuse_imu_mobility.devices.movesense.recording import read_recording_frame

    full = parse_acc_log(FIXTURE.read_bytes())
    # the first (shorter) sync saw the same moments with slightly different timestamps
    short = replace(
        full,
        t_utc_us=full.t_utc_us[:4000] + 7,
        acc_ms2=full.acc_ms2[:4000],
    )
    import_acc_log(short, tmp_path, "dev")
    assert len(read_recording_frame(tmp_path)[0]) == 4000
    import_acc_log(full, tmp_path, "dev")  # the grown log supersedes the earlier import
    frame, info = read_recording_frame(tmp_path)
    assert len(frame) == full.n and info.samples == full.n
    assert frame["time_utc_ns"].is_monotonic_increasing and frame["time_utc_ns"].is_unique
    assert info.last_sample_utc.startswith("2026-10-15T09:27:56")


def test_gap_inside_one_block_is_recorded(tmp_path: Path) -> None:
    from distrimuse_imu_mobility.devices.movesense.clock import TimedSamples
    from distrimuse_imu_mobility.devices.movesense.recording import RecordingWriter

    t = np.concatenate([np.arange(0, 100), np.arange(100 + 120_000, 100 + 120_100)]) * 1_000_000
    w = RecordingWriter(tmp_path, "dev", 1.0)
    w.write(
        TimedSamples(
            t.astype(np.int64) // 1000 + 1_700_000_000_000_000,
            np.zeros((200, 3)),
            np.zeros((200, 3)),
        )
    )
    w.close()
    assert len(w.info.gaps) == 1


# --- imm-logger --json ---------------------------------------------------------------------------


class _FakeDevice:
    """Stands in for a connected :class:`MovesenseLogger` holding the fixture log."""

    name = "Movesense 000000000123"

    def __init__(self) -> None:
        self.raw = FIXTURE.read_bytes()
        self.erased = False

    async def state(self) -> str:
        return "ready"

    async def battery(self) -> tuple[int, int]:
        return 90, 2809

    async def entries(self) -> list[LogEntry]:
        return [] if self.erased else [LogEntry(1, 1792056476, len(self.raw))]

    async def fetch(self, entry: LogEntry, progress: Callable[[int, int], None]) -> bytes:
        progress(len(self.raw) // 2, len(self.raw))
        progress(len(self.raw), len(self.raw))
        return self.raw

    async def erase(self) -> None:
        self.erased = True

    async def close(self) -> None:
        pass


def test_sync_json_prints_one_event_per_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from distrimuse_imu_mobility.cli import logger as cli

    dev = _FakeDevice()

    async def connect(*args: object, **kwargs: object) -> _FakeDevice:
        return dev

    monkeypatch.setattr(cli.MovesenseLogger, "connect", connect)
    with pytest.raises(SystemExit) as stop:
        cli.main(["sync", "--json", "--out", str(tmp_path / "rec"), "--erase"])
    assert stop.value.code == 0
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [e["event"] for e in events] == [
        "found",
        "progress",
        "progress",
        "log",
        "erased",
        "done",
    ]
    assert events[0] == {
        "event": "found",
        "name": dev.name,
        "logs": 1,
        "new": 1,
        "battery_pct": 90,
    }
    assert [e["pct"] for e in events[1:3]] == [50, 100]
    assert events[3]["samples"] == 9072 and events[3]["rate_hz"] == pytest.approx(26.949)
    assert events[4]["erased"] is True and dev.erased
