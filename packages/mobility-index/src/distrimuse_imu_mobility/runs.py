"""Run-length helpers shared by bouts, fragmentation, sleep and nocturnal metrics."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Runs:
    """Maximal runs of equal values: ``kinds[i]`` repeats ``lengths[i]`` times
    from ``starts[i]``."""

    starts: np.ndarray
    lengths: np.ndarray
    kinds: np.ndarray

    def of(self, value: object) -> tuple[np.ndarray, np.ndarray]:
        """(starts, lengths) of the runs equal to ``value``."""
        sel = self.kinds == value
        return self.starts[sel], self.lengths[sel]


def runs(x: np.ndarray) -> Runs:
    """Run-length encode a 1-D array (NaN-safe for float input: NaNs form their own runs)."""
    x = np.asarray(x)
    n = len(x)
    if n == 0:
        empty = np.array([], dtype=int)
        return Runs(empty, empty, np.array([], dtype=x.dtype))
    if x.dtype.kind == "f":
        nan = np.isnan(x)
        change = (x[1:] != x[:-1]) & ~(nan[1:] & nan[:-1])
    else:
        change = x[1:] != x[:-1]
    starts = np.concatenate([[0], np.flatnonzero(change) + 1])
    lengths = np.diff(np.concatenate([starts, [n]]))
    return Runs(starts, lengths, x[starts])


def fill_short_gaps(mask: np.ndarray, max_gap: int) -> np.ndarray:
    """Set ``False`` runs of length ≤ ``max_gap`` that sit between two ``True`` runs to ``True``."""
    out = np.asarray(mask, dtype=bool).copy()
    if max_gap <= 0 or not out.any():
        return out
    r = runs(out)
    for i, (s, length, v) in enumerate(zip(r.starts, r.lengths, r.kinds, strict=True)):
        interior = 0 < i < len(r.starts) - 1
        if not v and interior and length <= max_gap:
            out[s : s + length] = True
    return out


def drop_short_runs(mask: np.ndarray, min_len: int) -> np.ndarray:
    """Set ``True`` runs shorter than ``min_len`` to ``False``."""
    out = np.asarray(mask, dtype=bool).copy()
    r = runs(out)
    starts, lengths = r.of(True)
    for s, length in zip(starts, lengths, strict=True):
        if length < min_len:
            out[s : s + length] = False
    return out


def gini(values: np.ndarray) -> float:
    """Gini coefficient of non-negative values (0 = all equal, →1 = one value dominates)."""
    v = np.sort(np.asarray(values, dtype=float))
    n = len(v)
    if n == 0 or v.sum() == 0:
        return float("nan")
    cum = np.cumsum(v)
    return float((n + 1 - 2 * np.sum(cum) / cum[-1]) / n)
