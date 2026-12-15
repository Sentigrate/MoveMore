"""GSP decoding against notifications captured from a real Movesense (IMU9, 104 Hz).

Fixtures (copied data, not code): the first notifications of a DistriMuSe lab recording and the
CSV rows that recording produced, so the decoder is checked against ground truth bytes.
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from distrimuse_imu_mobility.devices.movesense.gsp import (
    ImuBatch,
    PacketAssembler,
    Response,
    decode_data,
    get_time_command,
    parse_detailed_time,
    put_utc_command,
    subscribe_command,
)

FIX = Path(__file__).parent / "fixtures"


def _notifications() -> list[bytes]:
    return [
        bytes.fromhex(line.strip())
        for line in (FIX / "movesense_imu9_raw.hex").read_text().splitlines()
        if line.strip()
    ]


def test_commands_bytes() -> None:
    assert subscribe_command(99, "IMU6", 104) == bytes([1, 99]) + b"/Meas/IMU6/104"
    assert get_time_command(2) == bytes([4, 2]) + b"/Time/Detailed"
    assert put_utc_command(1, 1) == bytes([8, 1]) + struct.pack("<Q", 1)
    with pytest.raises(ValueError):
        subscribe_command(rate_hz=100)


def test_decode_real_capture_matches_recorded_csv() -> None:
    asm = PacketAssembler(sensors=3, samples_per_packet=8)
    out = [asm.feed(n) for n in _notifications()]
    responses = [o for o in out if isinstance(o, Response)]
    batches = [o for o in out if isinstance(o, ImuBatch)]
    assert all(r.ok for r in responses)
    assert len(batches) == 2 and all(b.n == 8 for b in batches)

    time_resp = next(r for r in responses if r.ref == 2)
    clock = parse_detailed_time(time_resp)
    first_us = clock.epoch_of_relative_zero_us + batches[0].t0_ms * 1000

    expected = pd.read_csv(FIX / "movesense_imu9_expected.csv")
    assert first_us == pytest.approx(expected["timestamp"].iloc[0], abs=1)
    got = np.vstack([np.hstack([b.acc_ms2, b.gyr_dps, b.mag_ut]) for b in batches])
    cols = ["acc_x", "acc_y", "acc_z", "gyr_x", "gyr_y", "gyr_z", "mag_x", "mag_y", "mag_z"]
    np.testing.assert_allclose(got, expected[cols].to_numpy()[:16], rtol=1e-6)


def test_single_notification_packet_and_orphans() -> None:
    acc = np.arange(24, dtype="<f4").reshape(8, 3)
    gyr = -acc
    packet = bytes([2, 99]) + struct.pack("<I", 1234) + acc.tobytes() + gyr.tobytes()
    asm = PacketAssembler(sensors=2, samples_per_packet=8)
    batch = asm.feed(packet)  # large MTU: whole packet in part 1
    assert isinstance(batch, ImuBatch) and batch.t0_ms == 1234
    np.testing.assert_array_equal(batch.gyr_dps, -acc)
    assert asm.feed(bytes([3, 99]) + b"\x00" * 8) is None  # orphan part 2: dropped, no raise
    assert asm.dropped == 1
    split = asm.feed(packet[:100])
    assert split is None
    joined = asm.feed(bytes([3, 99]) + packet[100:])
    assert isinstance(joined, ImuBatch) and joined.n == 8


def _packet(t0: int, n: int) -> bytes:
    acc = np.arange(n * 3, dtype="<f4").reshape(n, 3) + t0
    return bytes([2, 99]) + struct.pack("<I", t0) + acc.tobytes() + (-acc).tobytes()


def test_low_rate_packets_arrive_whole_without_size_hint() -> None:
    """52/26 Hz: 4-sample packets fit one notification; size is inferred, no part 2 ever comes."""
    asm = PacketAssembler(sensors=2)
    assert asm.feed(_packet(0, 4)) is None  # held until the next packet proves no part 2
    first = asm.feed(_packet(77, 4))
    assert isinstance(first, ImuBatch) and first.t0_ms == 0 and first.n == 4
    second = asm.feed(_packet(154, 4))
    assert isinstance(second, ImuBatch) and second.t0_ms == 77
    assert asm.dropped == 0


def test_split_packet_still_joins_without_size_hint() -> None:
    asm = PacketAssembler(sensors=2)
    full = _packet(5, 8)
    assert asm.feed(full[:100]) is None
    joined = asm.feed(bytes([3, 99]) + full[100:])
    assert isinstance(joined, ImuBatch) and joined.n == 8 and joined.t0_ms == 5
    assert asm.dropped == 0


def test_truncated_held_packet_is_dropped_not_raised() -> None:
    asm = PacketAssembler(sensors=2)
    assert asm.feed(_packet(0, 8)[:100]) is None
    assert asm.feed(_packet(9, 4)) is None  # the 100-byte stub is ragged: counted, skipped
    assert asm.dropped == 1


def test_decode_rejects_ragged_payload() -> None:
    with pytest.raises(ValueError):
        decode_data(bytes([2, 99]) + struct.pack("<I", 0) + b"\x00" * 10, sensors=2)
