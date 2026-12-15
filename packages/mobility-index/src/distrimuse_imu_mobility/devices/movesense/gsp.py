"""Movesense GATT SensorData Protocol (GSP) — pure byte-level encoding/decoding, no BLE.

Re-implemented from the Movesense ``gatt_sensordata_app`` protocol description; the behaviour is
cross-checked in tests against packets captured from a real DistriMuSe recording.

Wire format
-----------
Commands (host → sensor, written to ``WRITE_UUID``)::

    SUBSCRIBE  [0x01, ref] + b"/Meas/IMU6/104"
    GET        [0x04, ref] + b"/Time/Detailed"
    PUT_UTC    [0x08, ref] + <Q utc_µs>
    UNSUBSCRIBE[0x02, ref]

Notifications (sensor → host, on ``NOTIFY_UUID``)::

    response   [0x01, ref, <H status>, payload…]           status 200 = OK
    data part1 [0x02, ref, <I t0_ms>, <f values…>]
    data part2 [0x03, ref, <f values…>]                    appended to part 1 (header stripped)

Data values are float32, **sensor-major**: n×3 accelerometer (m/s²), then n×3 gyroscope (deg/s),
then n×3 magnetometer (µT, IMU9 only). ``t0_ms`` is the first sample's time on the sensor's
relative millisecond clock; sample *i* is at ``t0_ms + i · 1000 / rate``. At 104 Hz a packet
carries 8 samples; with a small MTU it is split in two notifications, with a large MTU it can
arrive whole as a single part 1 — both are handled.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

import numpy as np

WRITE_UUID = "34800001-7185-4d5d-b431-630e7050e8f0"
NOTIFY_UUID = "34800002-7185-4d5d-b431-630e7050e8f0"

STATUS_OK = 200
#: Values beyond these limits are physically implausible for a wrist (sensor fault / bad decode).
MAX_ACC_MS2 = 200.0
MAX_GYR_DPS = 4000.0


class Command(IntEnum):
    SUBSCRIBE = 0x01
    UNSUBSCRIBE = 0x02
    FETCH_LOG = 0x03
    GET = 0x04
    CLEAR_LOGBOOK = 0x05
    PUT_DATALOGGER_CONFIG = 0x06
    PUT_SYSTEM_MODE = 0x07
    PUT_UTC = 0x08
    PUT_DATALOGGER_STATE = 0x09


class PacketType(IntEnum):
    RESPONSE = 0x01
    DATA = 0x02
    DATA_PART2 = 0x03


#: The reference id a PUT_UTC response carries. Every other command's response echoes the id that
#: was sent; PUT_UTC's comes back as 0 (Movesense Flash, "Default Firmware 1.0.1").
PUT_UTC_REPLY_REF = 0


class Ref(IntEnum):
    """Client-chosen reference ids that tag responses and data to their request."""

    PUT_UTC = 1
    GET_TIME = 2
    IMU = 99
    LOG_CONFIG = 102
    LOG_STATE = 103
    LOG_FETCH = 101
    LOG_ENTRIES = 109
    LOG_CLEAR = 106
    SYSTEM_MODE = 107
    GET_RESOURCE = 105


SENSORS_PER_MODE = {"IMU6": 2, "IMU9": 3}
SUPPORTED_RATES = (13, 26, 52, 104, 208, 416, 833, 1666)


def subscribe_command(ref: int = Ref.IMU, mode: str = "IMU6", rate_hz: int = 104) -> bytes:
    if mode not in SENSORS_PER_MODE:
        raise ValueError(f"mode must be one of {sorted(SENSORS_PER_MODE)}")
    if rate_hz not in SUPPORTED_RATES:
        raise ValueError(f"rate must be one of {SUPPORTED_RATES}")
    return bytes([Command.SUBSCRIBE, ref]) + f"/Meas/{mode}/{rate_hz}".encode()


# --- on-device logging (Movesense Flash DataLogger / Logbook) --------------------------------
#
# Wire format, as exposed by the Movesense Flash firmware's GSP service::
#
#     PUT_DATALOGGER_CONFIG [0x06, ref] + b"/Meas/Acc/26\0/Time/Detailed\0"
#     PUT_DATALOGGER_STATE  [0x09, ref, 3]  start logging   |   [0x09, ref, 2]  stop logging
#     GET                   [0x04, ref] + b"/Mem/Logbook/entries\0"      → 1 byte + n×16 B
#     FETCH_LOG             [0x03, ref] + <I log_id>    → status 200, then DATA / DATA_PART2
#                           notifications: <I offset> + bytes; an empty payload ends the log
#     CLEAR_LOGBOOK         [0x05, ref]
#     PUT_SYSTEM_MODE       [0x07, ref, 5]              reboot (needed again before another fetch)
#
# Stopping a log and the reboot leave the sensor silent until it is woken by a tap.

DATALOGGER_STATES = {1: "unknown", 2: "ready", 3: "logging"}
REBOOT_MODE = 5
TIME_PATH = "/Time/Detailed"


def datalogger_config_command(paths: list[str]) -> bytes:
    """Choose what the on-device logger records (``/Time/Detailed`` is always added)."""
    all_paths = [*paths, *([TIME_PATH] if TIME_PATH not in paths else [])]
    body = b"".join(p.encode() + b"\0" for p in all_paths)
    return bytes([Command.PUT_DATALOGGER_CONFIG, Ref.LOG_CONFIG]) + body


def datalogger_state_command(logging: bool) -> bytes:
    return bytes([Command.PUT_DATALOGGER_STATE, Ref.LOG_STATE, 3 if logging else 2])


def get_resource_command(path: str, ref: int = Ref.GET_RESOURCE) -> bytes:
    return bytes([Command.GET, ref]) + path.encode() + b"\0"


def fetch_log_command(log_id: int) -> bytes:
    return bytes([Command.FETCH_LOG, Ref.LOG_FETCH]) + struct.pack("<I", log_id)


def clear_logbook_command() -> bytes:
    return bytes([Command.CLEAR_LOGBOOK, Ref.LOG_CLEAR])


def reboot_command() -> bytes:
    return bytes([Command.PUT_SYSTEM_MODE, Ref.SYSTEM_MODE, REBOOT_MODE])


@dataclass(frozen=True)
class LogEntry:
    id: int
    last_modified: int  # sensor UTC seconds, when the log was last written
    size: int  # bytes of SBEM data


def parse_logbook_entries(payload: bytes) -> list[LogEntry]:
    """``GET /Mem/Logbook/entries`` payload: 1 byte, then n × (<I id, <I modified, <Q size>)."""
    body = payload[1:]
    return [LogEntry(*struct.unpack_from("<IIQ", body, o)) for o in range(0, len(body) - 15, 16)]


def parse_log_chunk(notification: bytes) -> tuple[int, bytes]:
    """A fetch DATA / DATA_PART2 notification → (byte offset in the log, bytes)."""
    if len(notification) < 6 or notification[0] not in (PacketType.DATA, PacketType.DATA_PART2):
        raise ValueError(f"not a log data notification: {notification[:6].hex()}")
    (offset,) = struct.unpack_from("<I", notification, 2)
    return offset, bytes(notification[6:])


def parse_energy(payload: bytes) -> tuple[int, int] | None:
    """``GET /System/Energy`` → (battery %, millivolts), or None if the payload is too short."""
    if len(payload) < 3:
        return None
    return payload[0], struct.unpack_from("<H", payload, 1)[0]


def unsubscribe_command(ref: int = Ref.IMU) -> bytes:
    return bytes([Command.UNSUBSCRIBE, ref])


def get_time_command(ref: int = Ref.GET_TIME) -> bytes:
    return bytes([Command.GET, ref]) + b"/Time/Detailed"


def put_utc_command(utc_us: int, ref: int = Ref.PUT_UTC) -> bytes:
    return bytes([Command.PUT_UTC, ref]) + struct.pack("<Q", utc_us)


@dataclass(frozen=True)
class Response:
    ref: int
    status: int
    payload: bytes

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK


@dataclass(frozen=True)
class DetailedTime:
    """``/Time/Detailed``: the sensor's UTC (µs) and relative clock (ms) at the same instant."""

    utc_us: int
    relative_ms: int
    tick_rate: int
    accuracy: int

    @property
    def epoch_of_relative_zero_us(self) -> int:
        """UTC (µs) of relative time 0 — add ``t_ms · 1000`` to timestamp any sample."""
        return self.utc_us - self.relative_ms * 1000


@dataclass(frozen=True)
class ImuBatch:
    """One decoded data packet: ``n`` consecutive samples starting at ``t0_ms`` (sensor clock)."""

    ref: int
    t0_ms: int
    acc_ms2: np.ndarray  # (n, 3)
    gyr_dps: np.ndarray  # (n, 3)
    mag_ut: np.ndarray | None = None  # (n, 3), IMU9 only

    @property
    def n(self) -> int:
        return int(self.acc_ms2.shape[0])

    def plausible(self) -> bool:
        vals = [self.acc_ms2, self.gyr_dps]
        if not all(np.isfinite(v).all() for v in vals):
            return False
        return bool(
            np.abs(self.acc_ms2).max() <= MAX_ACC_MS2 and np.abs(self.gyr_dps).max() <= MAX_GYR_DPS
        )


def parse_response(data: bytes) -> Response:
    if len(data) < 4 or data[0] != PacketType.RESPONSE:
        raise ValueError(f"not a response packet: {data[:4].hex()}")
    _, ref, status = struct.unpack_from("<BBH", data, 0)
    return Response(ref=ref, status=status, payload=bytes(data[4:]))


def parse_detailed_time(resp: Response) -> DetailedTime:
    """Decode the ``/Time/Detailed`` payload: <q utc_µs, I relative_ms, I tickrate, I accuracy>."""
    if len(resp.payload) < 20:
        raise ValueError(f"/Time/Detailed payload too short ({len(resp.payload)} bytes)")
    utc_us, rel_ms, tick, acc = struct.unpack_from("<qIII", resp.payload, 0)
    return DetailedTime(utc_us=utc_us, relative_ms=rel_ms, tick_rate=tick, accuracy=acc)


def decode_data(packet: bytes, sensors: int) -> ImuBatch:
    """Decode a *complete* data packet (part 1, or part 1 + part 2 payload)."""
    if len(packet) < 6:
        raise ValueError("data packet shorter than its 6-byte header")
    ref = packet[1]
    (t0_ms,) = struct.unpack_from("<I", packet, 2)
    body = len(packet) - 6
    per_sample = sensors * 3 * 4
    if body % per_sample:
        raise ValueError(f"{body} payload bytes is not a whole number of {sensors}-sensor samples")
    n = body // per_sample
    vals = np.frombuffer(packet, dtype="<f4", count=n * sensors * 3, offset=6).astype(np.float64)
    blocks = vals.reshape(sensors, n, 3)
    return ImuBatch(
        ref=ref,
        t0_ms=t0_ms,
        acc_ms2=blocks[0],
        gyr_dps=blocks[1],
        mag_ut=blocks[2] if sensors == 3 else None,
    )


class PacketAssembler:
    """Turn raw notifications into :class:`ImuBatch` / :class:`Response` objects.

    Never raises on protocol noise: an orphan part 2, a truncated part 1 or an unknown packet type
    is counted in ``self.dropped`` and skipped, because one bad notification must not end a
    multi-day recording.
    """

    def __init__(self, sensors: int = 2, samples_per_packet: int | None = None) -> None:
        """``samples_per_packet`` is an optional hint (8 at 104 Hz) that lets a packet that fits one
        notification be decoded immediately. Without it the packet size is inferred: the sensor
        sends fewer samples per packet at lower rates, so a packet may arrive whole in a single
        notification (no part 2). It is then decoded when the next data packet shows no part 2 is
        coming, one packet later."""
        self.sensors = sensors
        self.expected_len = (
            6 + samples_per_packet * sensors * 3 * 4 if samples_per_packet is not None else None
        )
        self._part1: dict[int, bytes] = {}
        self.dropped = 0

    def _flush_pending(self, ref: int) -> ImuBatch | None:
        """Decode a held packet that turned out to be complete (its part 2 never came)."""
        held = self._part1.pop(ref, None)
        if held is None:
            return None
        try:
            return decode_data(held, self.sensors)
        except ValueError, struct.error:
            self.dropped += 1
            return None

    def feed(self, data: bytes) -> ImuBatch | Response | None:
        if not data:
            return None
        kind = data[0]
        try:
            if kind == PacketType.RESPONSE:
                return parse_response(data)
            if kind == PacketType.DATA:
                ref = data[1]
                done = self._flush_pending(ref)
                if self.expected_len is not None and len(data) >= self.expected_len:
                    self._part1.pop(ref, None)  # whole packet in one notification
                    if done is not None:  # cannot happen in practice; never lose a batch
                        return done
                    return decode_data(bytes(data[: self.expected_len]), self.sensors)
                self._part1[ref] = bytes(data)
                return done
            if kind == PacketType.DATA_PART2:
                ref = data[1]
                first = self._part1.pop(ref, None)
                if first is None:
                    self.dropped += 1
                    return None
                return decode_data(first + bytes(data[2:]), self.sensors)
        except ValueError, struct.error:
            self.dropped += 1
            return None
        self.dropped += 1
        return None
