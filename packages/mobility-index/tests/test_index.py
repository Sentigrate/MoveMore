"""Composite index, its explanation, trends and alerts."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from distrimuse_imu_mobility.config import MetricsConfig
from distrimuse_imu_mobility.index.composite import explain, mobility_index, personal_zscores
from distrimuse_imu_mobility.index.trends import (
    detect_trends,
    persistent_alerts,
    trend_overlap,
    trend_spans,
)
from distrimuse_imu_mobility.metrics.sleep import sleep_shortfall
from distrimuse_imu_mobility.pipeline import compute_index
from distrimuse_imu_mobility.testing import T0


def _daily(
    days: int,
    rng: np.random.Generator,
    decline_from: int | None = None,
    decline_per_day: float = 0.0,
) -> pd.DataFrame:
    idx = pd.date_range(T0, periods=days, freq="D")
    base = {
        "mean_enmo_mg": 25.0,
        "steps": 4000.0,
        "peak30_cadence": 80.0,
        "long_bout_share_60s": 0.4,
        "astp": 0.3,
        "relative_amplitude": 0.8,
        "interdaily_stability": 0.6,
        "sleep_efficiency": 0.85,
    }
    frame = pd.DataFrame(
        {k: v * (1 + rng.normal(0, 0.05, days)) for k, v in base.items()}, index=idx
    )
    if decline_from is not None:
        factor = np.ones(days)
        t = np.arange(days) - decline_from
        factor[t > 0] = 1 - decline_per_day * t[t > 0]
        for col in base:
            frame[col] = frame[col] * (1 / factor if col == "astp" else factor)
    frame["valid_day"] = True
    return frame


def test_cold_start_and_invalid_days(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(0)
    daily = _daily(20, rng)
    daily.iloc[12, daily.columns.get_loc("valid_day")] = False
    out = mobility_index(daily, cfg.index)
    k = cfg.index.min_baseline_days
    assert (out["status"].iloc[:k] == "baseline_building").all()
    assert out["status"].iloc[12] == "invalid_wear"
    assert np.isnan(out["mobility_index"].iloc[12])
    assert out["mobility_index"].iloc[k + 1 :].drop(out.index[12]).notna().all()


def test_typical_days_score_near_50(cfg: MetricsConfig) -> None:
    out = mobility_index(_daily(90, np.random.default_rng(1)), cfg.index)
    assert out["mobility_index"].dropna().between(0, 100).all()
    assert out["mobility_index"].iloc[30:].mean() == pytest.approx(50, abs=5)


def test_contributions_explain_the_index_exactly(cfg: MetricsConfig) -> None:
    out = mobility_index(_daily(60, np.random.default_rng(2)), cfg.index).dropna(
        subset=["mobility_index"]
    )
    contrib = out.filter(like="contrib_").sum(axis=1)
    np.testing.assert_allclose(contrib, out["mobility_index"] - 50.0, atol=1e-9)


def test_bad_sleep_day_is_attributed_to_sleep(cfg: MetricsConfig) -> None:
    daily = _daily(40, np.random.default_rng(3))
    daily.iloc[-1, daily.columns.get_loc("sleep_efficiency")] = 0.40
    row = mobility_index(daily, cfg.index).iloc[-1]
    assert row["mobility_index"] < 45
    assert "sleep" in explain(row).split(":")[1].split(",")[0]


def test_sign_convention_astp_is_bad(cfg: MetricsConfig) -> None:
    daily = _daily(40, np.random.default_rng(4))
    daily.iloc[-1, daily.columns.get_loc("astp")] = 0.6  # twice as fragmented
    z = personal_zscores(daily, cfg.index).iloc[-1]
    assert z["z_astp"] < -2


def test_anchored_index_tracks_slow_decline_trailing_absorbs_it(cfg: MetricsConfig) -> None:
    daily = _daily(120, np.random.default_rng(5), decline_from=40, decline_per_day=0.004)
    trailing = mobility_index(daily, cfg.index, mode="trailing")["mobility_index"]
    anchored = mobility_index(daily, cfg.index, mode="anchored")["mobility_index"]
    assert anchored.iloc[-10:].mean() < 20
    assert trailing.iloc[-10:].mean() > anchored.iloc[-10:].mean() + 10


def test_trend_detection_flags_monthly_decline_not_noise(cfg: MetricsConfig) -> None:
    idx = pd.date_range(T0, periods=90, freq="D")
    rng = np.random.default_rng(6)
    flat = pd.Series(50 + rng.normal(0, 1, 90), index=idx)
    falling = flat.copy()
    falling.iloc[45:] -= np.arange(45) * 0.3  # ≈ −9 points/month on a level of 50
    assert (detect_trends(flat, cfg.index.trend)["trend_flag"] != 0).mean() < 0.05
    flags = detect_trends(falling, cfg.index.trend)["trend_flag"]
    assert (flags.iloc[-10:] == -1).all()
    spans = trend_spans(flags, -1, cfg.index.trend.window_days)
    score = trend_overlap(spans, [(idx[45], idx[-1])])
    assert score["trend_recall"] == 1.0


def test_trend_persistence_counts_calendar_days(cfg: MetricsConfig) -> None:
    idx = pd.date_range(T0, periods=90, freq="D")
    falling = pd.Series(50 + np.random.default_rng(6).normal(0, 1, 90), index=idx)
    falling.iloc[45:] -= np.arange(45) * 0.3
    sparse = falling.iloc[::2]  # one recorded day in two: no run of consecutive days
    trends = detect_trends(sparse, cfg.index.trend)
    assert (trends["trend_flag_raw"] == -1).sum() >= cfg.index.trend.min_persistence_days
    assert (trends["trend_flag"] == 0).all()
    assert trends.index.equals(sparse.index)


def test_persistence_alert(cfg: MetricsConfig) -> None:
    idx = pd.date_range(T0, periods=10, freq="D")
    index = pd.Series([50, 20, 20, 50, 20, 20, 20, 20, 50, 50], index=idx, dtype=float)
    alert = persistent_alerts(
        pd.DataFrame({"mobility_index": index}), cfg.index.alert, cfg.index.z_clip
    )
    # z = (20 − 50)/(50/3) = −1.8 ≤ −1.5; needs 3 consecutive days
    assert alert.tolist() == [False] * 6 + [True, True, False, False]


def test_compute_index_requires_min_valid_days(cfg: MetricsConfig) -> None:
    daily = _daily(10, np.random.default_rng(7))
    daily["valid_day"] = False
    daily.iloc[:2, daily.columns.get_loc("valid_day")] = True
    daily.insert(0, "subject_id", "r1")
    out = compute_index(daily, cfg)
    assert (out["status"] == "too_few_valid_days").all()
    assert out["mobility_index"].isna().all()


def test_provisional_index_scores_a_one_week_recording(cfg: MetricsConfig) -> None:
    daily = _daily(7, np.random.default_rng(8))
    daily.insert(0, "subject_id", "week")
    out = compute_index(daily, cfg)
    assert out["mobility_index"].isna().all()  # trailing baseline never fills in a week
    prov = out["prov_mobility_index"]
    assert prov.notna().all() and prov.between(0, 100).all()
    contrib = out.filter(like="prov_contrib_").sum(axis=1)
    np.testing.assert_allclose(contrib, prov - 50.0, atol=1e-9)


def test_sleep_shortfall_h_uses_only_baseline(cfg: MetricsConfig) -> None:
    spec = cfg.index.components["sleep_efficiency"]
    icfg = cfg.index.model_copy(
        update={"components": {"sleep_shortfall_h": spec.model_copy(update={"sign": -1})}}
    )
    daily = _daily(9, np.random.default_rng(42))
    daily["tst_h"] = [5.0, 6.0, 6.0, 7.0, 8.0, 8.0, 9.0, 5.0, 100.0]

    def current(hours: float) -> float:
        sample = daily.copy()
        sample.loc[sample.index[7], "tst_h"] = hours
        sample["sleep_shortfall_h"] = sleep_shortfall(sample["tst_h"])
        return float(personal_zscores(sample, icfg).iloc[7]["z_sleep_shortfall_h"])

    assert current(7) == pytest.approx(current(9))
    assert current(6) > current(5)
    assert current(7) > current(5)
    assert np.isnan(current(np.nan))
    daily["sleep_shortfall_h"] = sleep_shortfall(daily["tst_h"])
    assert personal_zscores(daily, icfg).iloc[:7].isna().all().all()


def test_main_sleep_pairs_exclude_gaps_and_nonwear() -> None:
    from distrimuse_imu_mobility.metrics.sleep import regularity_pairs

    start = pd.Timestamp("2020-01-01 12:00")
    days = set(pd.date_range("2020-01-02", periods=3))
    wear = np.ones(72, dtype=bool)
    sleep = np.tile(np.arange(24) < 8, 3)
    sleep[24] = False
    pairs = regularity_pairs(start, wear, sleep, days, 3600)
    assert list(pairs.values()) == [(23, 24), (23, 24)]
    wear[:7] = False
    assert len(regularity_pairs(start, wear, sleep, days, 3600)) == 1
    days.remove(pd.Timestamp("2020-01-03"))
    assert not regularity_pairs(start, wear, sleep, days, 3600)
