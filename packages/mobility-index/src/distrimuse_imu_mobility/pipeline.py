"""End-to-end orchestration: raw recording → daily metrics table → mobility index table.

    rec ─ resample ─ calibrate ─┬─ minute wear (metric 0)
                                ├─ minute ENMO ─ volume (1), fragmentation (4), rhythm (5)
                                ├─ step windows ─ steps (2), bouts (3)
                                ├─ 5 s z-angle ─ sleep (6)
                                └─ 1 s z-angle ─ nocturnal (7)
    daily table (one row per resident-day) ─ composite index (8) + trends + alerts

Sleep and nocturnal metrics belong to the night that **ended on the morning of** the row's date
("how did last night go?"), so a nurse reading day *d* sees the night of *d−1 → d*.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from distrimuse_imu_mobility.backends import StepCounter, make_step_counter
from distrimuse_imu_mobility.config import MetricsConfig
from distrimuse_imu_mobility.epochs import epoch_features, full_grid
from distrimuse_imu_mobility.index.composite import mobility_index
from distrimuse_imu_mobility.index.trends import detect_trends, persistent_alerts
from distrimuse_imu_mobility.metrics.bouts import daily_bouts, walking_bouts
from distrimuse_imu_mobility.metrics.circadian import rolling_rest_activity
from distrimuse_imu_mobility.metrics.fragmentation import daily_fragmentation
from distrimuse_imu_mobility.metrics.nocturnal import nightly_nocturnal
from distrimuse_imu_mobility.metrics.sleep import detect_sleep, regularity_pairs, sleep_shortfall
from distrimuse_imu_mobility.metrics.steps import daily_steps, steps_per_minute
from distrimuse_imu_mobility.metrics.volume import daily_volume
from distrimuse_imu_mobility.metrics.wear import daily_wear, has_enough_valid_days
from distrimuse_imu_mobility.preprocessing.calibration import CalibrationResult, calibrate
from distrimuse_imu_mobility.preprocessing.nonwear import MIN_WINDOW_COVERAGE, minute_wear
from distrimuse_imu_mobility.preprocessing.resample import resample_recording
from distrimuse_imu_mobility.schema import AccelRecording


@dataclass
class RecordingResult:
    """Everything computed for one recording; ``daily`` is the table the index consumes."""

    subject_id: str
    calibration: CalibrationResult
    minutes: pd.DataFrame
    step_windows: pd.DataFrame
    bouts: pd.DataFrame
    nights: pd.DataFrame
    daily: pd.DataFrame
    extras: dict[str, pd.DataFrame] = field(default_factory=dict)


def _wear_at(minutes: pd.DataFrame, index: pd.DatetimeIndex) -> pd.Series:
    worn = minutes["wear"].astype(bool)
    return pd.Series(
        worn.reindex(index.floor("min")).fillna(False).to_numpy(dtype=bool), index=index
    )


def preprocess(rec: AccelRecording, cfg: MetricsConfig) -> tuple[AccelRecording, CalibrationResult]:
    """Resample to the common rate, then auto-calibrate."""
    rec = resample_recording(rec, cfg.preprocessing.resample_hz)
    return calibrate(rec, cfg.preprocessing.calibration)


def step_metrics(
    rec: AccelRecording, minutes: pd.DataFrame, cfg: MetricsConfig, counter: StepCounter
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Step windows, walking bouts, daily steps and daily bout statistics (metrics 2–3).

    ``rec`` is the preprocessed recording; ``minutes`` carries the minute ``wear`` mask.
    """
    windows = counter(rec)
    windows = windows[_wear_at(minutes, windows.index).to_numpy()] if len(windows) else windows
    steps = daily_steps(steps_per_minute(windows), cfg.steps)
    bouts = walking_bouts(windows, counter.window_s, cfg.bouts)
    bout_stats = daily_bouts(bouts, windows, cfg.bouts)
    return windows, bouts, steps, bout_stats


def compute_recording(
    rec: AccelRecording,
    cfg: MetricsConfig,
    *,
    assume_worn: bool = False,
    step_counter: StepCounter | None = None,
    calibration: CalibrationResult | None = None,
) -> RecordingResult:
    """Compute metrics 0–7 for one recording.

    ``assume_worn`` skips non-wear detection (use for supervised lab sessions such as v35, which
    are far shorter than the 60 min non-wear window). Pass ``calibration`` when ``rec`` already
    went through :func:`preprocess`, so it is not resampled and calibrated twice.
    """
    if calibration is None:
        rec, calib = preprocess(rec, cfg)
    else:
        calib = calibration

    if assume_worn:
        minutes = full_grid(epoch_features(rec, 60.0), 60.0)
        wear = pd.DataFrame({"coverage": minutes["coverage"].fillna(0.0)})
        wear["wear"] = wear["coverage"] >= MIN_WINDOW_COVERAGE
    else:
        wear = minute_wear(rec, cfg.wear)
        minutes = full_grid(epoch_features(rec, 60.0), 60.0)
    minutes = minutes.drop(columns="coverage").join(wear, how="outer")
    minutes["wear"] = minutes["wear"].fillna(False).astype(bool)
    minutes["coverage"] = minutes["coverage"].fillna(0.0)

    wear_daily = daily_wear(minutes, cfg.wear)
    volume = daily_volume(minutes, cfg.volume)
    frag = daily_fragmentation(minutes, cfg.fragmentation)
    rhythm = rolling_rest_activity(minutes, wear_daily["valid_day"], cfg.circadian)

    counter = step_counter or make_step_counter(cfg)
    windows, bouts, steps, bout_stats = step_metrics(rec, minutes, cfg, counter)

    fine = full_grid(epoch_features(rec, cfg.epochs.fine_s), cfg.epochs.fine_s)
    fine["wear"] = _wear_at(minutes, fine.index)
    sleep = detect_sleep(fine, cfg.epochs.fine_s, cfg.sleep)
    one_s = full_grid(
        epoch_features(rec, cfg.nocturnal.movement_epoch_s), cfg.nocturnal.movement_epoch_s
    )
    nocturnal = nightly_nocturnal(one_s, sleep.nights, minutes, bouts, cfg.nocturnal)
    nightly = sleep.nights.join(nocturnal, how="outer")
    nightly.index = nightly.index + pd.Timedelta(days=1)  # attribute to the morning it ends

    daily = wear_daily.join([volume, frag, steps, bout_stats, rhythm], how="left").join(
        nightly, how="left"
    )
    if "sleep_shortfall_h" in cfg.index.components and "tst_h" in daily:
        daily["sleep_shortfall_h"] = sleep_shortfall(daily["tst_h"])
    if "sleep_regularity" in cfg.index.components:
        epochs = sleep.epochs
        eligible = set(daily.index[daily["valid_day"] & daily["spt_h"].gt(0)])
        pairs = regularity_pairs(
            epochs.index[0],
            epochs["wear"].to_numpy(bool),
            epochs["asleep"].to_numpy(bool),
            eligible,
            cfg.epochs.fine_s,
            cfg.sleep.day_start_hour,
        )
        daily["sleep_regularity"] = pd.Series(
            {d: 200 * agree / count - 100 for d, (agree, count) in pairs.items()}, dtype=float
        )
    daily.insert(0, "subject_id", rec.subject_id)
    daily["config_version"] = cfg.version
    daily["steps_backend"] = counter.name
    if model_sha := getattr(counter, "model_sha256", None):
        daily["steps_model_sha256"] = model_sha
    return RecordingResult(
        subject_id=rec.subject_id,
        calibration=calib,
        minutes=minutes,
        step_windows=windows,
        bouts=bouts,
        nights=sleep.nights,
        daily=daily,
        extras={"sleep_epochs": sleep.epochs},
    )


def compute_index(daily: pd.DataFrame, cfg: MetricsConfig) -> pd.DataFrame:
    """Mobility index for one or more residents (``daily`` has a ``subject_id`` column).

    Returns the trailing-baseline index (daily alerts, explanations) alongside the anchored index
    and its monthly trend flags.
    """
    tables = []
    for subject, d in daily.groupby("subject_id", sort=False):
        d = d.drop(columns="subject_id").sort_index()
        trailing = mobility_index(d, cfg.index, mode="trailing")
        anchored = mobility_index(d, cfg.index, mode="anchored")
        provisional = mobility_index(d, cfg.index, mode="provisional")
        trends = detect_trends(anchored["mobility_index"], cfg.index.trend)
        trends["alert"] = persistent_alerts(trailing, cfg.index.alert, cfg.index.z_clip)
        prov_cols = ["mobility_index"] + [c for c in provisional if c.startswith("contrib_")]
        table = (
            trailing.join(
                anchored[["mobility_index"]].rename(columns={"mobility_index": "anchored_index"})
            )
            .join(provisional[prov_cols].add_prefix("prov_"))
            .join(trends)
        )
        if not has_enough_valid_days(d, cfg.wear):
            table["mobility_index"] = float("nan")
            table["status"] = "too_few_valid_days"
        table.insert(0, "subject_id", subject)
        tables.append(table)
    return pd.concat(tables) if tables else pd.DataFrame()
