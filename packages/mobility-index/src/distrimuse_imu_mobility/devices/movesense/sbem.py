"""Parse the SBEM files a Movesense Flash writes when it logs on the device (acceleration only).

SBEM is Movesense's self-describing binary container. Re-implemented here from the file layout
(and cross-checked in tests against a real log decoded by Movesense's own ``sbem2json``)::

    "SBEM0112"                                   8-byte header
    chunk*   = id, length, payload               id/length: one byte, or 0xFF + uint16/uint32
    id == 0  = descriptor: <H data_id> + text lines ``<PTH>`` path, ``<FRM>`` format, ``<GRP>`` ids
    id  > 0  = data chunk whose layout is the descriptor with that id (a ``<GRP>`` lists the
               leaf descriptors it is made of, in order; leaves without ``<FRM>`` are markers)

For an acceleration log the leaves are ``MeasAcc.Timestamp`` (uint32 ms on the sensor clock),
``MeasAcc.ArrayAcc.x/y/z`` (float32, m/s²) and ``TimeDetailed.relativeTime/utcTime`` (the anchor
that turns the sensor clock into UTC). Samples arrive in packets of 1–8 samples sharing one
timestamp; sample *i* of a packet is placed ``i · dt`` after it, where ``dt`` is measured from the
packet spacing itself because the sensor's "26 Hz" actually runs at ≈26.9 Hz.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np

MAGIC = b"SBEM0112"
_ESCAPE = 0xFF
_FORMATS = {
    "int8": "b",
    "uint8": "B",
    "int16": "h",
    "uint16": "H",
    "int32": "i",
    "uint32": "I",
    "int64": "q",
    "uint64": "Q",
    "float32": "f",
    "float64": "d",
    "bool": "?",
}
#: A packet-to-packet step above this multiple of the typical spacing is a gap in the recording.
GAP_FACTOR = 3.0


@dataclass
class _Descriptor:
    path: str | None = None
    fmt: str | None = None  # struct code, None for markers / groups
    children: list[int] = field(default_factory=list)
    modifier: str | None = None


@dataclass
class AccLog:
    """Decoded acceleration log: absolute UTC time per sample, acceleration in m/s²."""

    t_utc_us: np.ndarray  # (n,) int64
    acc_ms2: np.ndarray  # (n, 3) float64
    rate_hz: float  # measured from packet spacing
    gaps: list[tuple[int, int]]  # (last_us_before, first_us_after), UTC µs
    truncated: bool = False  # the file ended inside a chunk (interrupted download)
    skipped_paths: list[str] = field(default_factory=list)  # logged resources we do not decode

    @property
    def n(self) -> int:
        return int(self.t_utc_us.size)


def _read_id_or_len(data: bytes, pos: int, wide: int) -> tuple[int, int]:
    first = data[pos]
    if first != _ESCAPE:
        return first, pos + 1
    return int.from_bytes(data[pos + 1 : pos + 1 + wide], "little"), pos + 1 + wide


def _chunks(data: bytes) -> Iterator[tuple[int | None, bytes]]:
    """Yield (id, payload); a final partial chunk yields (None, b"") to flag truncation."""
    if data[:4] != MAGIC[:4]:
        raise ValueError("not an SBEM file (missing 'SBEM' header)")
    pos = 8
    while pos < len(data):
        try:
            chunk_id, pos = _read_id_or_len(data, pos, 2)
            if pos >= len(data):
                raise IndexError
            length, pos = _read_id_or_len(data, pos, 4)
        except IndexError:
            yield None, b""
            return
        if pos + length > len(data):
            yield None, b""
            return
        yield chunk_id, data[pos : pos + length]
        pos += length


def _parse_descriptor(payload: bytes) -> tuple[int, _Descriptor]:
    (data_id,) = struct.unpack_from("<H", payload, 0)
    desc = _Descriptor()
    for line in payload[2:].decode("utf-8", "replace").replace("\0", "").splitlines():
        if line.startswith("<PTH>"):
            desc.path = line[5:].strip()
        elif line.startswith("<FRM>"):
            name = line[5:].split(",")[0].strip()
            if name not in _FORMATS:
                raise ValueError(f"unsupported SBEM format {name!r}")
            desc.fmt = _FORMATS[name]
        elif line.startswith("<GRP>"):
            desc.children = [int(x) for x in line[5:].split(",") if x.strip()]
        elif line.startswith("<MOD>"):
            desc.modifier = line[5:].strip()
    return data_id, desc


def _leaves(descs: dict[int, _Descriptor], data_id: int) -> list[_Descriptor]:
    d = descs[data_id]
    if d.children:
        return [leaf for child in d.children for leaf in _leaves(descs, child)]
    return [d] if d.fmt is not None and d.path else []


def parse_acc_log(data: bytes) -> AccLog:
    """Decode an acceleration log; ``ValueError`` if it has no samples or no UTC anchor."""
    descs: dict[int, _Descriptor] = {}
    layouts: dict[int, tuple[struct.Struct, list[str]]] = {}
    epoch0_us: int | None = None
    wraps = 0
    prev_rel = None
    times: list[int] = []  # packet start, UTC µs
    counts: list[int] = []
    packets: list[np.ndarray] = []
    skipped: set[str] = set()
    truncated = False

    for chunk_id, payload in _chunks(data):
        if chunk_id is None:
            truncated = True
            break
        if chunk_id == 0:
            data_id, desc = _parse_descriptor(payload)
            descs[data_id] = desc
            continue
        if chunk_id not in descs:
            continue
        if chunk_id not in layouts:
            leaves = _leaves(descs, chunk_id)
            if any(leaf.modifier for leaf in leaves):
                raise ValueError("SBEM value modifiers are not supported")
            layouts[chunk_id] = (
                struct.Struct("<" + "".join(leaf.fmt or "" for leaf in leaves)),
                [leaf.path or "" for leaf in leaves],
            )
        layout, paths = layouts[chunk_id]
        if layout.size != len(payload):
            continue  # not a fixed-size record we understand
        values = layout.unpack(payload)  # leaves in order; array leaves repeat their path
        if any(p.endswith("TimeDetailed.relativeTime") for p in paths):
            rel = next(v for p, v in zip(paths, values, strict=True) if p.endswith("relativeTime"))
            utc = next(v for p, v in zip(paths, values, strict=True) if p.endswith("utcTime"))
            epoch0_us = int(utc) - int(rel) * 1000
            wraps, prev_rel = 0, None  # a new anchor restarts the relative clock
            continue
        ts_at = next((i for i, p in enumerate(paths) if p.endswith("MeasAcc.Timestamp")), None)
        if ts_at is None:
            skipped.update(p for p in paths if "Meas" in p)
            continue
        if epoch0_us is None:
            raise ValueError("log has no /Time/Detailed anchor before its first sample")
        rel = int(values[ts_at])
        if prev_rel is not None and rel < prev_rel - 2**31:
            wraps += 1
        prev_rel = rel
        xyz = np.array(
            [v for p, v in zip(paths, values, strict=True) if "ArrayAcc" in p], dtype=np.float64
        ).reshape(-1, 3)  # x, y, z repeat per sample, in order
        times.append(epoch0_us + (rel + wraps * 2**32) * 1000)
        counts.append(len(xyz))
        packets.append(xyz)

    if not packets:
        raise ValueError("log contains no acceleration samples (is it a /Meas/Acc log?)")

    t0 = np.array(times, dtype=np.int64)
    n_per = np.array(counts)
    steps = np.diff(t0)
    spacing = steps / np.maximum(n_per[:-1], 1)  # µs per sample, packet to packet
    # packet timestamps are whole ms, so average the steady stretches (gaps excluded) rather than
    # taking the median, which would snap to a multiple of 1 ms / n
    steady = spacing[spacing < GAP_FACTOR * np.median(spacing)] if spacing.size else spacing
    typical = float(steady.mean()) if steady.size else 1e6 / 26.0
    t_parts, gaps = [], []
    for i, (start, n) in enumerate(zip(t0, n_per, strict=True)):
        t_parts.append(start + (np.arange(n) * typical).astype(np.int64))
        if i == 0:
            continue
        expected = typical * n_per[i - 1]
        if steps[i - 1] > GAP_FACTOR * expected:
            gaps.append((int(t_parts[i - 1][-1]), int(start)))
    return AccLog(
        t_utc_us=np.concatenate(t_parts),
        acc_ms2=np.vstack(packets),
        rate_hz=1e6 / typical,
        gaps=gaps,
        truncated=truncated,
        skipped_paths=sorted(skipped),
    )
