"""Daily metrics 0–7 on synthetic signals with known values."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from distrimuse_imu_mobility.backends.native.peak_steps import detect_steps
from distrimuse_imu_mobility.config import MetricsConfig
from distrimuse_imu_mobility.metrics.bouts import daily_bouts, walking_bouts
from distrimuse_imu_mobility.metrics.circadian import rest_activity_rhythm, rolling_rest_activity
from distrimuse_imu_mobility.metrics.fragmentation import daily_fragmentation
from distrimuse_imu_mobility.metrics.nocturnal import restless_episodes, turn_events
from distrimuse_imu_mobility.metrics.sleep import detect_sleep
from distrimuse_imu_mobility.metrics.steps import daily_steps, steps_per_minute
from distrimuse_imu_mobility.metrics.volume import daily_volume
from distrimuse_imu_mobility.metrics.wear import daily_wear
from distrimuse_imu_mobility.runs import gini
from distrimuse_imu_mobility.testing import T0, make_recording, minute_frame, still, walking

# --- metric 0 / 1 ----------------------------------------------------------------------------


def test_daily_wear_validity(cfg: MetricsConfig) -> None:
    wear = np.zeros(2 * 1440, dtype=bool)
    wear[: 17 * 60] = True  # day 1: 17 h worn → valid
    wear[1440 : 1440 + 10 * 60] = True  # day 2: 10 h → invalid
    daily = daily_wear(minute_frame(np.zeros(2 * 1440), wear=wear), cfg.wear)
    assert daily["valid_day"].tolist() == [True, False]
    assert daily["wear_h"].tolist() == [17.0, 10.0]


def test_volume_bands_and_mean(cfg: MetricsConfig) -> None:
    enmo = np.array([10.0] * 60 + [60.0] * 30 + [150.0] * 10)
    wear = np.ones(100, dtype=bool)
    wear[:5] = False  # five sedentary minutes not worn
    out = daily_volume(minute_frame(enmo, wear=wear), cfg.volume).iloc[0]
    assert (out["sedentary_min"], out["light_min"], out["mvpa_min"]) == (55, 30, 10)
    assert out["mean_enmo_mg"] == pytest.approx((55 * 10 + 30 * 60 + 10 * 150) / 95)


# --- metric 4 ---------------------------------------------------------------------------------


def test_fragmentation_regular_pattern(cfg: MetricsConfig) -> None:
    block = np.array([100.0] * 5 + [10.0] * 10)  # 5 min active, 10 min sedentary
    out = daily_fragmentation(minute_frame(np.tile(block, 20)), cfg.fragmentation).iloc[0]
    assert out["astp"] == pytest.approx(1 / 5)
    assert out["satp"] == pytest.approx(1 / 10)
    assert out["sed_bout_gini"] == pytest.approx(0.0, abs=1e-12)


def test_fragmentation_rises_when_same_volume_is_fragmented(cfg: MetricsConfig) -> None:
    sustained = np.tile([100.0] * 10 + [10.0] * 20, 10)
    fragmented = np.tile([100.0] * 2 + [10.0] * 4, 50)
    assert (sustained >= 45).sum() == (fragmented >= 45).sum()
    a = daily_fragmentation(minute_frame(sustained), cfg.fragmentation).iloc[0]["astp"]
    b = daily_fragmentation(minute_frame(fragmented), cfg.fragmentation).iloc[0]["astp"]
    assert b > a


def test_gini_extremes() -> None:
    assert gini(np.array([3.0, 3.0, 3.0])) == pytest.approx(0.0)
    assert gini(np.array([0.0, 0.0, 0.0, 10.0])) == pytest.approx(0.75)


# --- metric 5 ---------------------------------------------------------------------------------


def _daily_square_wave(days: int, active_from: int = 8, active_to: int = 22) -> np.ndarray:
    hour = np.arange(days * 1440) // 60 % 24
    return np.where((hour >= active_from) & (hour < active_to), 80.0, 5.0)


def test_perfectly_regular_rhythm(cfg: MetricsConfig) -> None:
    out = rest_activity_rhythm(minute_frame(_daily_square_wave(7)), cfg.circadian)
    assert out["interdaily_stability"] == pytest.approx(1.0)
    assert out["relative_amplitude"] == pytest.approx((80 - 5) / (80 + 5))
    assert out["m10_mg"] == pytest.approx(80.0)
    assert out["l5_mg"] == pytest.approx(5.0)
    assert out["l5_onset_h"] >= 22.0 or out["l5_onset_h"] <= 3.0  # L5 lies in the night block
    # Closed form: 14 jumps of 75 mg over 168 hourly bins with variance 75²·(14/24)·(10/24).
    n, jumps, var = 168, 14, 75**2 * (14 / 24) * (10 / 24)
    expected_iv = n * jumps * 75**2 / ((n - 1) * n * var)
    assert out["intradaily_variability"] == pytest.approx(expected_iv)


def test_noise_has_low_is_and_high_iv(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(7)
    hourly_noise = np.repeat(rng.uniform(0, 100, size=7 * 24), 60)
    out = rest_activity_rhythm(minute_frame(hourly_noise), cfg.circadian)
    assert out["interdaily_stability"] < 0.3
    assert out["intradaily_variability"] > 1.5  # white noise → IV ≈ 2


def test_rolling_rhythm_needs_consecutive_valid_days(cfg: MetricsConfig) -> None:
    frame = minute_frame(_daily_square_wave(9))
    valid = pd.Series(True, index=pd.date_range(T0, periods=9, freq="D"))
    valid.iloc[3] = False
    out = rolling_rest_activity(frame, valid, cfg.circadian)
    assert out["interdaily_stability"].notna().sum() == 0  # no 7-day run without day 3
    valid.iloc[3] = True
    out = rolling_rest_activity(frame, valid, cfg.circadian)
    assert out["interdaily_stability"].notna().tolist() == [False] * 6 + [True] * 3


# --- metric 2 / 3 -----------------------------------------------------------------------------


def test_native_step_counter_recovers_cadence(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(8)
    fs = 50
    v = np.concatenate(
        [still(fs * 60, rng), walking(fs * 120, fs, rng, step_hz=1.8), still(fs * 60, rng)]
    )
    windows = detect_steps(make_recording(v, fs), cfg.steps)
    walk = windows["walking"].to_numpy()
    assert not walk[:5].any() and not walk[-5:].any()
    assert walk[7:17].all()
    total = windows["steps"].sum()
    assert total == pytest.approx(1.8 * 120, rel=0.05)
    per_min = steps_per_minute(windows)
    out = daily_steps(per_min, cfg.steps).iloc[0]
    assert out["peak1_cadence"] == pytest.approx(108, abs=4)


def test_step_gate_rejects_aperiodic_motion(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(9)
    fs = 50
    v = still(fs * 120, rng)
    v += rng.normal(0, 0.15, size=v.shape)  # vigorous but aperiodic hand motion
    windows = detect_steps(make_recording(v, fs), cfg.steps)
    assert windows["walking"].mean() < 0.2


def test_bouts_merge_gaps_and_share(cfg: MetricsConfig) -> None:
    idx = pd.date_range(T0, periods=60, freq="10s")
    walking_mask = np.zeros(60, dtype=bool)
    walking_mask[0:3] = True  # 30 s bout
    walking_mask[10:20] = True  # 100 s ...
    walking_mask[21:40] = True  # ... + 1 window gap + 190 s → one 300 s bout
    windows = pd.DataFrame(
        {
            "walking": walking_mask,
            "steps": np.where(walking_mask, 18, 0),
            "cadence_spm": np.where(walking_mask, 108.0, 0.0),
        },
        index=idx,
    )
    bouts = walking_bouts(windows, 10.0, cfg.bouts)
    assert bouts["duration_s"].tolist() == [30.0, 300.0]
    day = daily_bouts(bouts, windows, cfg.bouts).iloc[0]
    assert day["n_bouts"] == 2
    assert day["long_bout_share_300s"] == pytest.approx(18 * 29 / (18 * 32))
    assert day["bout_cadence_median"] == pytest.approx(108.0)


# --- metric 6 / 7 -----------------------------------------------------------------------------


def _angle_day_night(days: int, rng: np.random.Generator, epoch_s: float = 5.0) -> pd.DataFrame:
    """z-angle: restless during the day, still 23:00–07:00 with a turn every 2 h."""
    idx = pd.date_range(
        T0 + pd.Timedelta(hours=12), periods=int(days * 86400 / epoch_s), freq=f"{int(epoch_s)}s"
    )
    hour = idx.hour + idx.minute / 60
    night = (hour >= 23) | (hour < 7)
    angle = np.where(night, -10.0, rng.uniform(-60, 60, len(idx)))
    turns = night & (idx.minute == 0) & (idx.second == 0) & (idx.hour % 2 == 1)
    angle = np.where(turns, 40.0, angle)
    return pd.DataFrame({"anglez_deg": angle, "enmo_mg": 0.0, "wear": True}, index=idx)


def test_hdcza_finds_the_night(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(10)
    res = detect_sleep(_angle_day_night(2, rng), 5.0, cfg.sleep)
    night = res.nights.iloc[0]
    assert abs((night["sleep_onset"] - (T0 + pd.Timedelta(hours=23))).total_seconds()) < 1800
    assert abs((night["wake_time"] - (T0 + pd.Timedelta(hours=31))).total_seconds()) < 1800
    assert night["sleep_efficiency"] > 0.9
    assert night["n_awakenings"] <= 5


def test_nightstand_is_not_sleep(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(11)
    frame = _angle_day_night(1, rng)
    frame["wear"] = False
    res = detect_sleep(frame, 5.0, cfg.sleep)
    assert res.nights["spt_h"].isna().all()


def test_restless_rule(cfg: MetricsConfig) -> None:
    base = T0 + pd.Timedelta(hours=2)
    five_in_50s = pd.DatetimeIndex([base + pd.Timedelta(seconds=s) for s in (0, 10, 20, 35, 50)])
    four = five_in_50s[:4]
    spread = pd.DatetimeIndex([base + pd.Timedelta(seconds=s) for s in (0, 20, 40, 60, 80)])
    noc = cfg.nocturnal
    assert len(restless_episodes(five_in_50s, noc)) == 1
    assert len(restless_episodes(four, noc)) == 0
    assert len(restless_episodes(spread, noc)) == 0  # 5 turns but over 80 s


def test_turn_events_merge_close_epochs(cfg: MetricsConfig) -> None:
    idx = pd.date_range(T0, periods=30, freq="1s")
    angle = np.zeros(30)
    angle[5:8] = [30, 60, 90]  # one turn spread over 3 s
    angle[20] = 40  # a second turn
    fine = pd.DataFrame({"anglez_deg": angle, "enmo_mg": 0.0}, index=idx)
    assert len(turn_events(fine, cfg.nocturnal)) == 2


def test_nightly_nocturnal_values(cfg: MetricsConfig) -> None:
    from distrimuse_imu_mobility.metrics.nocturnal import nightly_nocturnal

    noc = cfg.nocturnal
    onset, wake = T0 + pd.Timedelta(hours=23), T0 + pd.Timedelta(hours=31)
    idx = pd.date_range(T0 + pd.Timedelta(hours=22), T0 + pd.Timedelta(hours=32), freq="1s")
    fine = pd.DataFrame({"anglez_deg": 0.0, "enmo_mg": 0.0}, index=idx)
    burst = T0 + pd.Timedelta(hours=26)
    for s in (0, 10, 20, 35, 50):  # five turns in 50 s: one restless episode
        fine.loc[burst + pd.Timedelta(seconds=s), "anglez_deg"] = 40.0
    fine.loc[T0 + pd.Timedelta(hours=28), "anglez_deg"] = 40.0  # an isolated turn
    fine.loc[T0 + pd.Timedelta(hours=31, minutes=30), "anglez_deg"] = 40.0  # after waking
    minutes = pd.DataFrame(
        {"enmo_mg": 10.0, "wear": True}, index=pd.date_range(idx[0], idx[-1], freq="min")
    )
    off = slice(T0 + pd.Timedelta(hours=25), T0 + pd.Timedelta(hours=26))
    minutes.loc[off, "enmo_mg"], minutes.loc[off, "wear"] = 1000.0, False  # not worn: ignored
    bouts = pd.DataFrame(
        {
            "start": [T0 + pd.Timedelta(hours=27), T0 + pd.Timedelta(hours=27.5), wake],
            "duration_s": [60.0, 10.0, 120.0],
        }
    )
    nights = pd.DataFrame(
        {"sleep_onset": [onset, pd.NaT], "wake_time": [wake, pd.NaT]},
        index=pd.DatetimeIndex([T0, T0 + pd.Timedelta(days=1)]),
    )
    out = nightly_nocturnal(fine, nights, minutes, bouts, noc)
    first = out.iloc[0]
    assert first["turn_events"] == 6 and first["restless_episodes"] == 1
    assert first["restless_min"] == pytest.approx(50 / 60)
    assert first["night_enmo_mg"] == pytest.approx(10.0)
    assert first["bed_exits"] == 1  # only the ≥ 30 s walk that starts inside the sleep window
    assert out.iloc[1].drop("night_enmo_mg").isna().all()  # no sleep window found


def test_sleep_summary_values(cfg: MetricsConfig) -> None:
    from distrimuse_imu_mobility.metrics.sleep import _summarise_night

    times = pd.date_range(T0 + pd.Timedelta(hours=22), periods=1000, freq="5s")
    spt = np.zeros(1000, dtype=bool)
    spt[10:730] = True  # 720 epochs × 5 s = 1 h
    asleep = spt.copy()
    asleep[100:124] = False  # 2 min awake: an awakening
    asleep[300:306] = False  # 30 s awake: below min_awakening_min, still WASO
    row = _summarise_night(times, spt, asleep, 5.0, 0.2, cfg.sleep)
    assert row["sleep_onset"] == times[10]
    assert row["wake_time"] == times[729] + pd.Timedelta(seconds=5)
    assert row["spt_h"] == pytest.approx(1.0)
    assert row["tst_h"] == pytest.approx((720 - 30) * 5 / 3600)
    assert row["sleep_efficiency"] == pytest.approx(690 / 720)
    assert row["waso_min"] == pytest.approx(2.5)
    assert row["n_awakenings"] == 1 and row["hdcza_threshold_deg"] == 0.2
