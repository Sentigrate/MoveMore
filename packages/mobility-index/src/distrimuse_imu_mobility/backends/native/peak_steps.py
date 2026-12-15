"""Native wrist step counter: gated peak detection on the band-passed acceleration magnitude.

Per clock-aligned window of ``window_s`` seconds:

1. ‖a‖ is band-passed to ``bandpass_hz`` (zero-phase Butterworth, per contiguous segment).
2. **Walking gate** — the window is walking when the band-passed signal moves enough
   (std ≥ ``min_std_g``) *and* is periodic: the normalised autocorrelation has a peak
   ≥ ``min_regularity`` at a lag inside the plausible step period (1 / ``step_freq_hz``).
3. In walking windows, steps are the peaks of the band-passed signal, at least
   ``min_peak_distance_s`` apart and with prominence ≥ ``peak_prominence_std`` × std.

The gate is what keeps arm gestures (eating, washing) from being counted as steps; it is the
part tuned on OxWalk's training participants. Licence-free by construction; ``stepcount``
(Small et al. 2024) is the pretrained alternative behind the same interface.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from scipy.signal import butter, find_peaks, sosfiltfilt

from distrimuse_imu_mobility.config import StepsConfig
from distrimuse_imu_mobility.preprocessing.resample import contiguous_segments
from distrimuse_imu_mobility.schema import AXES, AccelRecording

WINDOW_COLUMNS = ["walking", "steps", "cadence_spm", "regularity", "std_g"]


def _bandpassed_magnitude(rec: AccelRecording, cfg: StepsConfig) -> pd.Series:
    sos = bandpass_sos(rec.fs, cfg)
    min_len = 3 * (2 * cfg.filter_order + 1) * 2
    mag = np.linalg.norm(rec.data[list(AXES)].to_numpy(dtype=float), axis=1)
    out = np.full(len(mag), np.nan)
    for sl in contiguous_segments(rec.data.index, rec.fs):
        if sl.stop - sl.start > min_len:
            out[sl] = sosfiltfilt(sos, mag[sl])
    return pd.Series(out, index=rec.data.index)


def _autocorr_regularity(x: np.ndarray, lag_lo: int, lag_hi: int) -> float:
    x = x - x.mean()
    denom = float(np.dot(x, x))
    if denom == 0 or lag_hi <= lag_lo:
        return 0.0
    n = len(x)
    spec = np.fft.rfft(x, 2 * n)
    acf = np.fft.irfft(spec * np.conj(spec))[:n] / denom
    # Unbiased normalisation so long lags are not penalised for having fewer overlapping samples.
    acf = acf * n / (n - np.arange(n))
    return float(np.max(acf[lag_lo : lag_hi + 1]))


def bandpass_sos(fs: float, cfg: StepsConfig) -> np.ndarray:
    """The step band-pass filter (second-order sections) at sample rate ``fs``."""
    return butter(cfg.filter_order, cfg.bandpass_hz, btype="bandpass", fs=fs, output="sos")


def _step_lags(fs: float, cfg: StepsConfig) -> tuple[int, int]:
    """Autocorrelation lag range (samples) of a plausible step period."""
    return max(1, int(np.floor(fs / cfg.step_freq_hz[1]))), int(np.ceil(fs / cfg.step_freq_hz[0]))


def _peak_distance(fs: float, cfg: StepsConfig) -> int:
    return max(1, round(cfg.min_peak_distance_s * fs))


def _gate(std: Any, regularity: Any, cfg: StepsConfig) -> Any:
    """Walking gate; works on scalars and on per-window Series."""
    return (std >= cfg.min_std_g) & (regularity >= cfg.min_regularity)


@dataclass(frozen=True)
class WindowDecision:
    walking: bool
    std_g: float
    regularity: float
    peaks: np.ndarray  # sample indices of steps inside the window (empty unless walking)


def evaluate_window(x: np.ndarray, fs: float, cfg: StepsConfig) -> WindowDecision:
    """Walking gate + step peaks for one band-passed magnitude window.

    Used by the online detector on sliding windows. It applies the same gate and peak rules as
    :func:`window_features` + :func:`apply_gate`; only the filtering differs (the online detector
    band-passes each interpolated window, the offline counter whole contiguous segments).
    """
    std = float(x.std())
    reg = _autocorr_regularity(x, *_step_lags(fs, cfg)) if std > 0 else 0.0
    walking = bool(_gate(std, reg, cfg))
    peaks = np.array([], dtype=int)
    if walking:
        dist = _peak_distance(fs, cfg)
        peaks, _ = find_peaks(x, distance=dist, prominence=cfg.peak_prominence_std * std)
    return WindowDecision(walking, std, reg, peaks)


def window_features(
    rec: AccelRecording, cfg: StepsConfig, prominences: tuple[float, ...] | None = None
) -> pd.DataFrame:
    """Gate-independent per-window features: ``std_g``, ``regularity``, ``duration_s`` and
    ``peaks_<p>`` (peak count at prominence ``p`` × std) for each requested prominence.

    Split from :func:`apply_gate` so threshold tuning can reuse one feature pass.
    """
    proms = prominences or (cfg.peak_prominence_std,)
    cols = ["std_g", "regularity", "duration_s", *[f"peaks_{p:g}" for p in proms]]
    if rec.data.empty:
        return pd.DataFrame(columns=cols, index=pd.DatetimeIndex([], name="epoch"))
    bp = _bandpassed_magnitude(rec, cfg)
    win_len = round(cfg.window_s * rec.fs)
    lag_lo, lag_hi = _step_lags(rec.fs, cfg)
    min_dist = _peak_distance(rec.fs, cfg)

    rows: dict[pd.Timestamp, list[float]] = {}
    for start, chunk in bp.groupby(bp.index.floor(pd.Timedelta(seconds=cfg.window_s))):
        x = chunk.to_numpy()
        x = x[np.isfinite(x)]
        if len(x) < 0.9 * win_len:
            continue
        std = float(x.std())
        reg = _autocorr_regularity(x, lag_lo, lag_hi) if std > 0 else 0.0
        peaks = [
            float(len(find_peaks(x, distance=min_dist, prominence=p * std)[0])) if std > 0 else 0.0
            for p in proms
        ]
        rows[start] = [std, reg, len(x) / rec.fs, *peaks]
    out = pd.DataFrame.from_dict(rows, orient="index", columns=cols)
    out.index.name = "epoch"
    return out


def apply_gate(features: pd.DataFrame, cfg: StepsConfig) -> pd.DataFrame:
    """Walking gate + step counts from :func:`window_features` output."""
    walking = _gate(features["std_g"], features["regularity"], cfg)
    peaks = features[f"peaks_{cfg.peak_prominence_std:g}"]
    steps = peaks.where(walking, 0.0).astype(int)
    out = pd.DataFrame(
        {
            "walking": walking.astype(bool),
            "steps": steps,
            "cadence_spm": steps * 60.0 / features["duration_s"],
            "regularity": features["regularity"],
            "std_g": features["std_g"],
        },
        index=features.index,
    )
    return out[WINDOW_COLUMNS]


def detect_steps(rec: AccelRecording, cfg: StepsConfig) -> pd.DataFrame:
    """Per-window ``walking``, ``steps``, ``cadence_spm``, ``regularity``, ``std_g``."""
    return apply_gate(window_features(rec, cfg), cfg)
